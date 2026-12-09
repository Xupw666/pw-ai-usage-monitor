"""Versioned facts, atomic journal exports, timezone and lightweight projection."""
from __future__ import annotations
import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

RECIPIENT = "joxupw@gmail.com"
BEIJING = ZoneInfo("Asia/Shanghai")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
CATEGORIES = ("软件开发", "制图设计", "研发工艺", "摸索对话", "企业管理", "文档处理", "投资研究", "知识学习", "家庭生活", "其他待分类")
TOOLS = ("codex", "claude", "antigravity")
KINDS = ("work", "usage", "source", "heartbeat")

def now():
    return datetime.now(timezone.utc).isoformat()

def parse_time(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return dt.astimezone(timezone.utc)

def clock_labels(value):
    dt = parse_time(value)
    return {"utc": dt.isoformat(), "beijing": dt.astimezone(BEIJING).isoformat(), "los_angeles": dt.astimezone(LOS_ANGELES).isoformat()}

def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()

def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", value):
        raise ValueError("标识只允许字母、数字、点、冒号、下划线及连字符，最长200字符")
    return value

def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def default_home():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Pw-Ai Usage Monitor"
    return Path.home() / "Library/Application Support/Pw-Ai Usage Monitor"

class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        self.db = self.root / "monitor.sqlite3"
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS facts(seq INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT NOT NULL,id TEXT NOT NULL,origin TEXT NOT NULL,body TEXT NOT NULL,hash TEXT NOT NULL,local INTEGER NOT NULL,UNIQUE(kind,id));
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,body TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,last_attempt TEXT,error TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS received(id TEXT PRIMARY KEY,hash TEXT NOT NULL,received_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS received_payloads(id TEXT PRIMARY KEY,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS peers(id TEXT PRIMARY KEY,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS archive_entries(id TEXT PRIMARY KEY,archived INTEGER NOT NULL DEFAULT 0);
            """)
        self.db.chmod(0o600)

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.db, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
        try:
            with c:
                yield c
        finally:
            c.close()

    def get(self, key, default=None, c=None):
        if c is None:
            with self.connect() as conn:
                return self.get(key, default, conn)
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, key, value, c=None):
        if c is None:
            with self.connect() as conn:
                return self.set(key, value, conn)
        c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, encoded(value)))

    def init(self, name, role="collector"):
        if role not in {"collector", "hub"}:
            raise ValueError("角色无效")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            cfg = self.get("config", c=c)
            if cfg:
                if cfg["role"] != role:
                    raise ValueError("已有运行目录不能变更角色，请使用独立目录")
                return cfg
            cfg = {"schema": 1, "device_id": "dev-" + uuid.uuid4().hex, "name": str(name)[:120], "role": role,
                   "recipient": RECIPIENT, "schedule": ["09:00", "16:30"], "timezone": "Asia/Shanghai",
                   "enabled": True, "sources": [], "created_at": now()}
            self.set("config", cfg, c)
            return cfg

    def config(self):
        cfg = self.get("config")
        if not cfg:
            raise ValueError("请先运行 init")
        return cfg

    def insert(self, kind, body, *, local=True, c=None):
        if c is None:
            with self.connect() as conn:
                return self.insert(kind, body, local=local, c=conn)
        if kind not in KINDS:
            raise ValueError("记录类型无效")
        identifier(body["id"])
        identifier(body["device_id"])
        if body.get("schema") != 1 or len(encoded(body).encode()) > 256_000:
            raise ValueError("记录版本不支持或记录过大")
        parse_time(body["at"])
        h = digest(body)
        old = c.execute("SELECT hash FROM facts WHERE kind=? AND id=?", (kind, body["id"])).fetchone()
        if old:
            if old[0] != h:
                raise ValueError("相同记录ID内容冲突，需追加修订记录")
            return False
        c.execute("INSERT INTO facts(kind,id,origin,body,hash,local) VALUES(?,?,?,?,?,?)", (kind, body["id"], body["device_id"], encoded(body), h, int(local)))
        return True

    def facts(self, kind=None):
        with self.connect() as c:
            rows = c.execute("SELECT * FROM facts" + (" WHERE kind=?" if kind else "") + " ORDER BY seq", (kind,) if kind else ()).fetchall()
        return [{**dict(r), "body": json.loads(r["body"])} for r in rows]

WORK_FIELDS = {"id", "work_id", "revision_of", "tool", "project", "session_id", "turn_id", "category", "tags", "stage", "title", "goal", "actions", "decisions", "result", "verification", "risks", "blocker", "next_action", "artifacts", "files", "git", "summary"}
WORK_TEXT = {"title", "goal", "result", "verification", "risks", "blocker", "next_action", "summary", "decisions"}

def write_work(store, raw):
    if not isinstance(raw, dict) or set(raw) - WORK_FIELDS:
        raise ValueError("日志字段无效；时间、设备和Token由程序取得")
    for key in ("tool", "project", "title", "work_id", "id"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise ValueError("缺少 " + key)
    if raw["tool"] not in TOOLS or raw.get("stage") not in {"begin", "progress", "finish", "blocked", "failed", "cancelled", "correction"}:
        raise ValueError("工具或阶段无效")
    identifier(raw["work_id"])
    identifier(raw["id"])
    if raw.get("category", "其他待分类") not in CATEGORIES:
        raise ValueError("使用类别无效")
    for k in WORK_TEXT:
        if k in raw and (not isinstance(raw[k], str) or len(raw[k]) > 24000):
            raise ValueError(k + " 必须为不超过24000字符的文字")
    for k in ("tags", "actions", "artifacts", "files"):
        if k in raw and (not isinstance(raw[k], list) or len(raw[k]) > 40 or any(not isinstance(v, str) or len(v) > 4000 for v in raw[k])):
            raise ValueError(k + " 必须为至多40项文字列表")
    if raw.get("git") and (not isinstance(raw["git"], dict) or set(raw["git"]) - {"branch", "commit", "restore_point", "rollback", "recovery_verification"} or any(not isinstance(v, str) for v in raw["git"].values())):
        raise ValueError("Git字段无效")
    cfg = store.config()
    # Idempotency compares user content before assigning a fresh timestamp.
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        old = c.execute("SELECT body FROM facts WHERE kind='work' AND id=?", (raw["id"],)).fetchone()
        if old:
            old = json.loads(old[0])
            if old.get("submission_hash") != digest(raw):
                raise ValueError("相同记录ID内容冲突")
            body = old
        else:
            if raw.get("revision_of"):
                previous = c.execute("SELECT body FROM facts WHERE kind='work' AND id=?", (raw["revision_of"],)).fetchone()
                if not previous or json.loads(previous[0])["work_id"] != raw["work_id"]:
                    raise ValueError("修订目标不存在或不属于同一事项")
            body = {**raw, "schema": 1, "device_id": cfg["device_id"], "at": now(), "category": raw.get("category", "其他待分类"), "submission_hash": digest(raw), "provenance": "agent_reported"}
            store.insert("work", body, c=c)
    export_journals(store)
    return body

SECRET = re.compile(r"(?i)(\b(?:api[_-]?key|password|passwd|authorization|access[_-]?token|secret)\s*[:=]\s*)[^\s,;]+|\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,})")

def scrub(value):
    if isinstance(value, str):
        text = SECRET.sub("[凭据已遮蔽]", value)
        return re.sub(r"(?:/Users/[^/\s]+|[A-Za-z]:[\\/]Users[\\/][^\\/\s]+)", "~", text)
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value

def light(kind, body):
    if kind != "work":
        return scrub(body)
    fields = {"schema", "id", "device_id", "at", "work_id", "revision_of", "tool", "project", "session_id", "turn_id", "category", "tags", "stage", "title", "goal", "summary", "result", "verification", "risks", "blocker", "next_action", "artifacts", "git", "provenance"}
    result = {k: v for k, v in body.items() if k in fields}
    result["projection"] = "light-v1"
    truncated = []
    for key in WORK_TEXT:
        if key in result and len(result[key]) > 1200:
            result[key] = result[key][:1200] + "…（详细记录保留本机）"
            truncated.append(key)
    if truncated:
        result["truncated_fields"] = truncated
    return scrub(result)

def markdown(body, lightweight=False):
    data = light("work", body) if lightweight else body
    times = clock_labels(data["at"])
    # JSON escaping keeps embedded multiline text intact in one physical line.
    def line(v):
        return json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v).replace("\r", "").replace("\n", "<br>")
    title = line(data["title"])
    out = [f"### {times['beijing'][:10]}_{title}", f"- 记录ID：{data['id']}", f"- 事项ID：{data['work_id']}", f"- 记录时间：北京时间 {times['beijing']} / 洛杉矶时间 {times['los_angeles']}"]
    labels = {"device_id": "设备", "tool": "执行工具", "project": "项目", "category": "使用类别", "stage": "阶段", "goal": "目标", "summary": "本轮摘要", "actions": "工作过程", "decisions": "关键判断", "result": "结果", "verification": "验证结果", "risks": "风险", "blocker": "阻碍", "next_action": "下一步", "artifacts": "成果", "files": "相关文件", "git": "版本恢复依据", "revision_of": "修订来源"}
    out.extend(f"- {label}：{line(data[key])}" for key, label in labels.items() if data.get(key))
    return "\n".join(out) + "\n\n"

def export_journals(store):
    # Serialize both rendering and archive membership so concurrent writers cannot
    # replace a newer export with an older snapshot. All facts remain immutable.
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        rows = [json.loads(r[0]) for r in c.execute("SELECT body FROM facts WHERE kind='work' AND local=1 ORDER BY seq")]
        archived = {r[0] for r in c.execute("SELECT id FROM archive_entries WHERE archived=1")}
        groups = {}
        for body in rows:
            groups.setdefault(body["project"], []).append(body)
        for project, records in groups.items():
            folder = store.root / "journals" / digest(project)[:16]
            active = [r for r in records if r["id"] not in archived]
            header = f"# {project.replace(chr(10), ' ')} AI 作业日志\n\n"
            length = len(header.splitlines()) + sum(len(markdown(r).splitlines()) for r in active)
            if length > 350:
                while active and length > 100:
                    first = active.pop(0)
                    archived.add(first["id"])
                    c.execute("INSERT OR REPLACE INTO archive_entries VALUES(?,1)", (first["id"],))
                    length -= len(markdown(first).splitlines())
            archive = [r for r in records if r["id"] in archived]
            atomic(folder / "AI-作业日志.md", header + "".join(markdown(r) for r in active))
            atomic(folder / "AI-作业日志存档.md", f"# {project} AI 作业日志存档\n\n" + "".join(markdown(r) for r in archive))
            atomic(folder / "轻量日志.md", header + "".join(markdown(r, True) for r in active))
        return len(rows)
