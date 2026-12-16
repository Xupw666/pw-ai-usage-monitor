"""One local work journal per Beijing day, append-only month archives.

The original work and metering facts remain authoritative. Frozen pages live in
the same SQLite database so a retry, missing view or crash cannot change them.
"""
from collections import defaultdict
import hashlib
from html import escape
import json
import re

from .core import BEIJING, atomic, digest, encoded, markdown, now, parse_time
from .folders import project_record
from .usage_report import build, task_key, totals

FOLDER = "作业日志"
TODAY = "AI-作业日志.md"
HISTORY = "历史存档"


def local_day(timestamp):
    return parse_time(timestamp).astimezone(BEIJING).date().isoformat()


def archive_name(day):
    return "AI-" + day[:7].replace("-", "") + "-作业日志存档.md"


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _schema(c):
    # No executescript: keep the caller's BEGIN IMMEDIATE across this migration.
    c.execute("""CREATE TABLE IF NOT EXISTS journal_originals(
                 id TEXT PRIMARY KEY, body TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS journal_parts(
                 seq INTEGER PRIMARY KEY, day TEXT NOT NULL, live INTEGER NOT NULL,
                 ids TEXT NOT NULL, meter TEXT NOT NULL, body TEXT NOT NULL)""")
    c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS journal_one_live
                 ON journal_parts(live) WHERE live=1""")


def _legacy(store, c, rows):
    """Capture detailed blocks verbatim once. Never ingest light/date/chat copies."""
    if c.execute("SELECT 1 FROM journal_parts LIMIT 1").fetchone():
        return
    root = store.root / "journals"
    if not root.is_dir():
        return
    if root.is_symlink():
        raise ValueError("旧日志根目录为外部链接，已停止导入")
    expected = {r["id"]: r for r in rows}
    seen = set()
    for folder in root.iterdir():
        if not re.fullmatch("[0-9a-f]{16}", folder.name):
            continue
        if folder.is_symlink():
            raise ValueError("项目目录为外部链接，已停止导入")
        for name in ("AI-作业日志存档.md", TODAY):
            path = folder / name
            if path.is_symlink():
                raise ValueError("旧日志为外部链接，已停止导入")
            if not path.is_file():
                continue
            blocks = re.split(r"(?m)(?=^### )", path.read_bytes().decode("utf-8"))
            for block in blocks[1:]:
                lines = block.splitlines()
                ident = lines[1].removeprefix("- 记录ID：") if len(lines) > 1 else ""
                row = expected.get(ident)
                if not row or digest(row["project"])[:16] != folder.name or ident in seen:
                    raise ValueError("旧版详细日志与数据库不一致，请核对 " + str(path))
                seen.add(ident)
                c.execute("INSERT INTO journal_originals VALUES(?,?)", (ident, block))


def _cell(value):
    return escape(" ".join(str(value).split()), quote=False).replace("|", "｜").replace("[", "［").replace("]", "］")


def _amount(usage, field="total_tokens"):
    if not usage or not usage["requests"]:
        return "待采集"
    if usage["missing"][field] == usage["requests"]:
        return "不可获取"
    suffix = "（部分）" if usage["missing"][field] else ""
    return f"{usage['known'][field]:,}" + suffix


def _meters(report, device):
    """Scope every number to one device and one Beijing day, including late usage."""
    values = defaultdict(dict)
    for d in report["days"]:
        if d["device_id"] != device:
            continue
        values[d["date"]]["device"] = (_amount(d["usage"]),
                                      _amount(d["unassigned"]) if d["unassigned"]["requests"] else "0")
    models = defaultdict(set)
    for event in report["allocations"]:
        if event["device_id"] == device and event["task_key"] and event["model"]:
            models[local_day(event["at"]), event["task_key"]].add(event["model"])
    for task in report["tasks"]:
        if task["device_id"] != device:
            continue
        for d in task["days"]:
            usage = d["usage"]
            pct = d["share_of_observed_known_tokens_pct"]
            share = "—" if pct is None or usage["missing"]["total_tokens"] == usage["requests"] else f"{pct:g}%"
            names = "、".join(sorted(models[d["date"], task["task_key"]])) or "—"
            values[d["date"]][task["task_key"]] = (
                names, _amount(usage, "input_total_tokens"), _amount(usage, "cache_read_tokens"),
                _amount(usage, "output_total_tokens"), _amount(usage), share)
    return values


def _meter_lines(rows, meter):
    total, other = meter.get("device", ("待采集", "—"))
    lines = [f"当日已知 Token **{total}**　·　其中未归属 {other}", ""]
    tasks = {task_key(r): r for r in rows}
    if tasks:
        lines.extend(["| 项目 | 事项 ID | 工具 | 模型 | 输入 | 其中缓存 | 输出 | 当日已知 Token | 占设备当日已知量 |",
                      "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |"])
        for key, r in tasks.items():
            numbers = meter.get(key, ("—", "—", "—", "—", "待采集", "—"))
            cells = [r["project"], r["work_id"], r["tool"], *numbers]
            lines.append("| " + " | ".join(map(_cell, cells)) + " |")
        lines.extend(["", "同一事项的多条记录共用一份用量。缺失值不代表零。", ""])
    return "\n".join(lines) + "\n"


def _turns(report):
    turns = defaultdict(list)
    for e in report["allocations"]:
        if e["task_key"]:
            turns[(e["task_key"], local_day(e["at"]), e["session_id"], e["turn_id"])].append(e)
    return turns


def _entries(rows, originals, report, turns):
    parts = []
    for r in rows:
        if r["id"] in originals:
            text = originals[r["id"]]
        else:
            text = markdown(r)
            view = report["records"][r["id"]]
            events = [e for turn in view["turn_ids"] for e in turns.get(
                (task_key(r), local_day(r["at"]), r.get("session_id"), turn), ())]
            amount = _amount(totals(events))
            text += f"- 本轮 Token（限当日）　{amount}（同轮快照不累加）\n\n"
        parts.append(text if text.endswith("\n\n") else text + "\n\n")
    return "".join(parts)


def _prepare(store, c, today):
    _schema(c)
    cfg = store.get("config", c=c)
    device = cfg["device_id"]
    live = c.execute("SELECT seq,day,body FROM journal_parts WHERE live=1").fetchone()
    if live and live["day"] > today:
        raise ValueError("本机日期早于已写日志，已保留原文件，请核对系统时间")
    if live and live["day"] < today:
        # Seal the exact last published text. Late events get separate appendices.
        store.set("journal_predecessor", _hash(live["body"].encode("utf-8")), c)
        # Move behind any late appendices written since this live day began.
        c.execute("UPDATE journal_parts SET live=0, seq=(SELECT max(seq)+1 FROM journal_parts) WHERE live=1")
        live = None
    rows = [json.loads(x[0]) for x in c.execute(
        "SELECT body FROM facts WHERE kind='work' AND local=1 ORDER BY seq")]
    if any(r["device_id"] != device for r in rows):
        raise ValueError("本机作业中混有其他设备，未合并")
    _legacy(store, c, rows)
    originals = dict(c.execute("SELECT id,body FROM journal_originals"))
    activities = [json.loads(x[0]) for x in c.execute("SELECT body FROM activities")]
    groups = defaultdict(list)
    for row in rows:
        day = local_day(row["at"])
        if day > today:
            raise ValueError("发现未来日期的作业，请核对系统时间")
        groups[day].append(row if row["id"] in originals else project_record(row, activities))
    groups.setdefault(today, [])
    report = build(store, c)
    meters = _meters(report, device)
    turns = _turns(report)
    known = set()
    last = {}
    for part in c.execute("SELECT day,ids,meter FROM journal_parts WHERE live=0 ORDER BY seq"):
        known.update(json.loads(part["ids"]))
        last[part["day"]] = part["meter"]
    # Usage alone never creates a work entry. A previously empty day may receive late data.
    for day in last:
        groups.setdefault(day, [])
    for day, records in sorted(groups.items()):
        records.sort(key=lambda r: parse_time(r["at"]))
        fresh = [r for r in records if r["id"] not in known]
        meter = meters.get(day, {})
        fingerprint = digest(meter)
        current = day == today
        if day in last:
            if not fresh and last[day] == fingerprint:
                continue
            text = f"## {day} · 补记（北京时间）\n\n"
            text += "以下用量更新原日数值，不重复相加。\n\n" + _meter_lines(records, meter)
        else:
            text = f"# {day} · AI 作业日志\n\n北京时间　·　设备 {_cell(cfg['name'])}\n\n"
            text += _meter_lines(records, meter)
        text += _entries(fresh, originals, report, turns)
        ids = encoded([r["id"] for r in fresh])
        if current and live and live["body"] != text:
            # If the process dies after replace but before the DB commits,
            # the last staged live file must remain a recognized predecessor.
            store.set("journal_predecessor", _hash(live["body"].encode("utf-8")), c)
        if current and live:
            c.execute("UPDATE journal_parts SET ids=?,meter=?,body=? WHERE seq=? AND body!=?",
                      (ids, fingerprint, text, live["seq"], text))
        else:
            c.execute("INSERT INTO journal_parts(day,live,ids,meter,body) VALUES(?,?,?,?,?)",
                      (day, int(current), ids, fingerprint, text))
    return len(rows)


def _safe_directory(path):
    if path.is_symlink():
        raise ValueError("日志目录为外部链接，拒绝覆盖")
    path.mkdir(mode=0o700, exist_ok=True)


def _write(path, data, previous=(), archive=False):
    if path.is_symlink():
        raise ValueError("日志文件为外部链接，拒绝覆盖")
    if path.exists():
        actual = path.read_bytes()
        if actual == data:
            return
        if not (data.startswith(actual) if archive else _hash(actual) in previous):
            raise ValueError(f"{path.name} 有外部改动，保留现场，请先核对")
    atomic(path, data.decode("utf-8"))
    if path.read_bytes() != data:
        raise OSError("日志落盘核验失败，已保留数据库原文")


def _publish(store, c):
    root = store.root / FOLDER
    _safe_directory(root)
    _safe_directory(root / HISTORY)
    # Month files are byte-prefix extensions only. The live file changes last.
    # Untouched historical months need no read or rewrite on routine checks.
    published = store.get("journal_months", {}, c)
    months = c.execute("""SELECT substr(day,1,7), max(seq) FROM journal_parts
                          WHERE live=0 GROUP BY substr(day,1,7) ORDER BY 1""").fetchall()
    signature = {}
    for month, seq in months:
        path = root / HISTORY / archive_name(month)
        if path.is_symlink():
            raise ValueError("存档为外部链接，拒绝覆盖")
        def version():
            st = path.stat()
            return [seq, st.st_size, st.st_mtime_ns, st.st_ino]
        if not path.is_file() or published.get(month) != version():
            blocks = c.execute("""SELECT body FROM journal_parts WHERE live=0 AND
                                  substr(day,1,7)=? ORDER BY seq""", (month,))
            data = "".join(r[0] for r in blocks).encode("utf-8")
            _write(path, data, archive=True)
        signature[month] = version()
    if signature != published:
        store.set("journal_months", signature, c)
    data = c.execute("SELECT body FROM journal_parts WHERE live=1").fetchone()[0].encode("utf-8")
    _write(root / TODAY, data, previous={store.get("journal_live_hash", c=c), store.get("journal_predecessor", c=c)})
    if store.get("journal_live_hash", c=c) != _hash(data):
        store.set("journal_live_hash", _hash(data), c)


def export_daily(store):
    # Snapshot before touching files. Re-read after reacquiring the lock so
    # concurrent writers can publish only the newest committed version.
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        count = _prepare(store, c, local_day(now()))
        c.commit()
        c.execute("BEGIN IMMEDIATE")
        _publish(store, c)
    return count
