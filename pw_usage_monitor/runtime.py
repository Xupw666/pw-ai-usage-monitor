"""Short deterministic ticks, durable schedule slots and single-process lease."""
from __future__ import annotations
import os
import socket
import imaplib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from .core import BEIJING, LOS_ANGELES, clock_labels, now, parse_time
from .collectors import collect, coverage
from .secrets import CredentialError
from .transport import peers, packet, queue_packet, queue_incremental, fetch_mail, send_pending

@contextmanager
def process_lock(store):
    path = store.root / "worker.lock"
    handle = path.open("a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if handle.read(1) == b"": handle.write(b"0"); handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    except (BlockingIOError, PermissionError) as exc:
        raise ValueError("后台任务正在运行，本次跳过") from exc
    finally:
        if locked:
            if os.name == "nt":
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()

def due_slot(cfg, at):
    local = at.astimezone(BEIJING)
    candidates = []
    for day in (local.date() - timedelta(days=1), local.date()):
        for value in cfg["schedule"]:
            hour, minute = map(int, value.split(":"))
            dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=BEIJING)
            if dt <= local:
                candidates.append(dt)
    return max(candidates).astimezone(timezone.utc)

def change_schedule(store, times):
    import re
    if not isinstance(times, list) or len(times) != 2 or len(set(times)) != 2 or any(not isinstance(t, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in times):
        raise ValueError("请填写两个不同的北京时间HH:MM")
    cfg = store.config(); cfg["schedule"] = sorted(times); store.set("config", cfg)
    return cfg["schedule"]

def tick(store, vault, at=None, *, collect_fn=collect, fetch_fn=fetch_mail, send_fn=send_pending):
    if store.get("record_only", False): return record_tick(store)
    at = at or datetime.now(timezone.utc)
    result = {"at": at.isoformat(), "collection": [], "queued": 0, "sent": 0, "received": {}, "issues": []}
    with process_lock(store):
        cfg = store.config()
        if not cfg["enabled"]:
            return {"status": "paused"}
        result["collection"] = collect_fn(store)
        if cfg["role"] == "collector":
            from .core import export_journals
            export_journals(store)
        if not store.get("mail") or not peers(store):
            result["issues"].append("等待本机邮箱授权与设备接入；日志已保留")
        else:
            try:
                if cfg["role"] == "collector":
                    target = peers(store)[0]
                    if store.get("registration_pending"):
                        queue_packet(store, packet(store, vault, target["device_id"], "registration"))
                        store.set("registration_pending", False)
                    slot = due_slot(cfg, at)
                    previous = store.get("schedule_slot")
                    if previous is None or slot > parse_time(previous):
                        day = at.astimezone(BEIJING).date().isoformat()
                        heartbeat = store.get("heartbeat_day") != day
                        result["queued"] = queue_incremental(store, vault, heartbeat)
                        # Queue and source cursor are durable before advancing schedule.
                        store.set("schedule_slot", slot.isoformat())
                        if result["queued"]: store.set("heartbeat_day", day)
                result["sent"] += send_fn(store, vault, at=at)
            except (ValueError, OSError, CredentialError):
                result["issues"].append("发送队列待处理：检查接入和本机授权")
            try:
                result["received"] = fetch_fn(store, vault)
            except (ValueError, OSError, CredentialError, imaplib.IMAP4.error):
                result["issues"].append("收件检查未成功：检查网络和本机授权")
            try:
                result["sent"] += send_fn(store, vault, at=at)
            except (ValueError, OSError, CredentialError):
                result["issues"].append("回执发送待重试")
        result["coverage"] = coverage(store)
        store.set("last_tick", result)
    return result

def status(store):
    cfg = store.config()
    with store.connect() as c:
        batches = [dict(r) for r in c.execute("SELECT id,status,attempts,last_attempt,error FROM batches ORDER BY rowid DESC LIMIT 100")]
        counts = {r[0]: r[1] for r in c.execute("SELECT kind,count(*) FROM facts GROUP BY kind")}
    result = {"config": cfg, "mail": store.get("mail"), "peers": peers(store), "last_tick": store.get("last_tick"),
            "counts": counts, "record_only": store.get("record_only", False), "activity": __import__(__package__ + ".activity", fromlist=["overview"]).overview(store), "batches": batches, "coverage": coverage(store), "home": str(store.root)}
    if cfg["role"] == "hub" and (store.root / "local-collector/monitor.sqlite3").exists():
        from .core import Store
        result["local_collector"] = status(Store(store.root / "local-collector"))
    return result


def record_tick(store):
    """Never opens the credential vault or any mail connection."""
    from .activity import observe
    from .core import export_journals
    with process_lock(store):
        if not store.config()["enabled"]: return {"status": "paused"}
        result = {"at": now(), "mode": "record_only", "collection": collect(store), "activity": observe(store), "mail_attempted": False}
        # observe() publishes after collection. Roll over even if no observer
        # is configured or no user applications are open.
        if not result["activity"].get("enabled"):
            export_journals(store)
        result["coverage"] = coverage(store)
        store.set("last_tick", result)
        return result
