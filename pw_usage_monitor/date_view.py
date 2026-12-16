"""Local read-only date views over immutable work facts, including archived rows."""
from collections import defaultdict
from html import escape
import re
from unicodedata import normalize


from .core import BEIJING, LOS_ANGELES, atomic, digest, parse_time, scrub
from .usage_report import task_key

DIRECTORY = "00_按日期查看"
INDEX = "00_日期索引.md"
OVERVIEW = "00_当天总览.md"
STAGES = {"begin": "开始", "progress": "进展", "finish": "完成", "blocked": "受阻",
          "failed": "失败", "cancelled": "取消", "correction": "修正"}
RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]) *(?:\.|$)")


def inline(value):
    """Keep untrusted text on one line and disable embedded links and images."""
    text = " ".join(str(scrub(value)).split())
    return re.sub(r"([\\|\[\]*_\x60~])", r"\\\1", escape(text, quote=False))


def link_path(filename):
    return re.sub(r"[%#?()\[\] ]", lambda m: f"%{ord(m[0]):02X}", filename)


def project_files(projects):
    # Preserve first-seen order from the append-only stream, even for late work.
    used = {name.casefold() for name in (OVERVIEW, "AI-作业日志.md", "AI-作业日志存档.md", "轻量日志.md")}
    files = {}
    for project in projects:
        name = normalize("NFC", scrub(project))
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+', "-", name)
        stem = stem.strip(". ")[:42].rstrip(". ") or "未命名项目"
        if RESERVED.match(stem):
            stem = "_" + stem
        filename = stem + ".md"
        counter = 0
        while filename.casefold() in used:
            counter += 1
            filename = f"{stem}-{digest([project, counter])[:6]}.md"
        used.add(filename.casefold())
        files[project] = filename
    return files


def save(path, lines):
    text = "\n".join(lines).rstrip() + "\n"
    if path.is_symlink():
        raise ValueError("日期查看文件不允许指向其他位置")
    if not path.exists() or path.read_bytes() != text.encode("utf-8"):
        atomic(path, text)


def usage_cells(snapshot):
    if not snapshot:
        return "待采集", "—"
    u = snapshot["usage"]
    if u["requests"] == u["missing"]["total_tokens"]:
        return "不可获取", "—"
    total = f"{u['known']['total_tokens']:,}"
    if u["missing"]["total_tokens"]:
        total += "（部分）"
    pct = snapshot["share_of_observed_known_tokens_pct"]
    return total, "—" if pct is None else ("<0.01%" if 0 < pct < 0.01 else f"{pct:.2f}%")


def project_page(day, project, entries):
    lines = [f"# {day} · {inline(project)}", "",
             f"[当天总览]({OVERVIEW}) · [全部日期](../{INDEX})", "",
             "按最新记录在前排列。时间按北京显示，括号内为洛杉矶当地时间。", ""]
    for bj, row in entries:
        la = bj.astimezone(LOS_ANGELES)
        stage = STAGES.get(row["stage"], row["stage"])
        lines.extend([f"## {bj:%H:%M:%S} · {inline(stage)} · {inline(row['title'])}", "",
                      f"（洛杉矶 {la:%Y-%m-%d %H:%M:%S %Z}） · {inline(row['category'])} · "
                      f"{inline(row['tool'])} · 事项 {inline(row['work_id'])}", ""])
        for key, label in (("project_folder_path", "项目目录"), ("goal", "目标"),
                           ("summary", "本轮工作"), ("result", "结果"), ("verification", "验证"),
                           ("blocker", "阻碍"), ("risks", "风险"), ("next_action", "下一步"),
                           ("artifacts", "成果"), ("revision_of", "修正原记录")):
            value = row.get(key)
            if value:
                lines.append(f"- **{label}**　" + inline("、".join(value) if isinstance(value, list) else value))
        lines.extend([f"- 记录 ID　{inline(row['id'])}", ""])
    return lines


def export_dates(store, rows, report):
    root = store.root / "journals" / DIRECTORY
    if root.is_symlink():
        raise ValueError("日期查看目录不允许指向其他位置")
    calendar = defaultdict(lambda: defaultdict(list))
    for row in rows:
        bj = parse_time(row["at"]).astimezone(BEIJING)
        calendar[bj.date().isoformat()][row["project"]].append((bj, row))
    # Each task may have multiple logs, or continue across Beijing midnight.
    tasks = {task_key(r): report["records"][r["id"]]["task"] for r in rows}
    snapshots = {(key, d["date"]): d for key, task in tasks.items() for d in task["days"]}
    dates = sorted(calendar, reverse=True)
    index = ["# 按日期查看作业", "",
             "按北京时间归日，最新日期在前。含活动日志和历史存档，仅列已写入的作业记录。", ""]
    if not dates:
        index.append("暂无作业记录。")
    else:
        index.extend([f"**[打开最近一天 · {dates[0]}]({dates[0]}/{OVERVIEW})**", "",
                      "| 日期 | 项目 | 事项 | 记录 | 直接查看项目 |",
                      "| --- | ---: | ---: | ---: | --- |"])
    for day in dates:
        folder = root / day
        if folder.is_symlink():
            raise ValueError("日期目录不允许指向其他位置")
        groups = calendar[day]
        files = project_files(groups)
        latest = {}
        for project, entries in groups.items():
            # Newest submission wins for two entries at exactly the same time.
            entries.reverse()
            entries.sort(key=lambda pair: pair[0], reverse=True)
            for stamp, row in entries:
                latest.setdefault(task_key(row), (stamp, row))
            save(folder / files[project], project_page(day, project, entries))
        projects = sorted(groups, key=lambda p: groups[p][0][0], reverse=True)
        count = sum(map(len, groups.values()))
        links = " · ".join(f"[{inline(p)}]({day}/{link_path(files[p])})" for p in projects)
        index.append(f"| [{day}]({day}/{OVERVIEW}) | {len(groups)} | {len(latest)} | {count} | {links} |")
        overview = [f"# {day} · 作业总览", "",
                    f"[全部日期](../{INDEX}) · {len(groups)} 个项目 · {len(latest)} 个事项 · {count} 条记录", "",
                    "点击项目查看当天全部记录。每个事项只列当天最后一条，阶段取自作业日志。", "",
                    "| 北京时间 | 项目 | 事项 | 最新阶段 | 类别 | 工具 | 当日已知 Token | 占设备当日已知量 |",
                    "| --- | --- | --- | --- | --- | --- | ---: | ---: |"]
        for key, (stamp, row) in sorted(latest.items(), key=lambda item: item[1][0], reverse=True):
            project = row["project"]
            amount, share = usage_cells(snapshots.get((key, day)))
            overview.append(f"| {stamp:%H:%M} | [{inline(project)}]({link_path(files[project])}) | "
                            f"{inline(row['title'])} · {inline(row['work_id'])} | "
                            f"{inline(STAGES.get(row['stage'], row['stage']))} | {inline(row['category'])} | "
                            f"{inline(row['tool'])} | {amount} | {share} |")
        overview.extend(["", "仅统计当天可归属到该事项的已采集用量。占比按该设备当天全部已知用量计算。"
                         "跨日事项分日显示，未归属或当天无作业记录的用量不会单独列为事项。缺失用量不等于零。"])
        save(folder / OVERVIEW, overview)
    save(root / INDEX, index)
