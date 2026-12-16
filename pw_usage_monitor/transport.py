"""Bounded signed mail packets; no downloaded content is ever executed."""
from __future__ import annotations
import email
import hashlib
import hmac
import imaplib
import json
import re
import smtplib
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import default
from email.utils import parseaddr
from .core import RECIPIENT, Store, encoded, digest, identifier, light, markdown, now, parse_time
from .secrets import CredentialError

PROTOCOL = "pw-ai-usage/1"
MAX_PACKET = 2 * 1024 * 1024
MAX_MAIL = 6 * 1024 * 1024
BATCH_BUDGET = 512 * 1024  # leaves room for MIME, readable MD and JSONL copies
ADDRESS = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+")

def tls_context():
    context = ssl.create_default_context()
    # Python.org OpenSSL on macOS otherwise depends on an external Python
    # certificate path that does not exist on a clean recipient computer.
    import sys
    if sys.platform == "darwin":
        import subprocess
        roots = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-p", "/System/Library/Keychains/SystemRootCertificates.keychain"], check=True, capture_output=True, text=True, timeout=10).stdout
        if not roots.strip(): raise ValueError("无法读取系统信任证书，邮件未连接")
        context.load_verify_locations(cadata=roots)
    return context

def email_address(value):
    if not isinstance(value, str) or not ADDRESS.fullmatch(value):
        raise ValueError("邮箱地址无效")
    return value

def peers(store):
    with store.connect() as c:
        return [json.loads(r[0]) for r in c.execute("SELECT body FROM peers ORDER BY id")]

def peer(store, ident):
    return next((p for p in peers(store) if p["device_id"] == ident), None)

def save_peer(store, p, c=None):
    if c is None:
        with store.connect() as conn:
            return save_peer(store, p, conn)
    c.execute("INSERT INTO peers VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body", (p["device_id"], encoded(p)))

def enroll(store, vault, device_id, address, name):
    cfg = store.config()
    if cfg["role"] != "hub":
        raise ValueError("请在汇集主机登记设备")
    identifier(device_id)
    email_address(address)
    if peer(store, device_id):
        raise ValueError("设备已登记；禁止静默重置密钥")
    secret = uuid.uuid4().hex + uuid.uuid4().hex
    vault.set("peer:" + device_id, secret)
    save_peer(store, {"device_id": device_id, "address": address, "name": name[:120], "enabled": True, "registered_at": now()})
    return {"schema": 1, "hub_id": cfg["device_id"], "device_id": device_id, "recipient": RECIPIENT, "sender": address, "secret": secret}

def import_enrollment(store, vault, data):
    cfg = store.config()
    if cfg["role"] != "collector" or data.get("schema") != 1 or data.get("recipient") != RECIPIENT or data.get("device_id") != cfg["device_id"]:
        raise ValueError("接入文件与本设备或固定收件邮箱不符")
    identifier(data["hub_id"])
    email_address(data["sender"])
    if not re.fullmatch(r"[a-f0-9]{64}", data.get("secret", "")):
        raise ValueError("接入密钥格式无效")
    existing = peers(store)
    if existing and (existing[0]["device_id"] != data["hub_id"] or vault.get("peer:" + data["hub_id"]) != data["secret"]):
        raise ValueError("已有其他接入关系，不自动覆盖")
    vault.set("peer:" + data["hub_id"], data["secret"])
    save_peer(store, {"device_id": data["hub_id"], "address": RECIPIENT, "name": "汇集主机", "enabled": True})
    store.set("enrolled_sender", data["sender"])

def configure_mail(store, vault, settings, password):
    allowed = {"address", "smtp_host", "smtp_port", "imap_host", "imap_port"}
    if set(settings) - allowed:
        raise ValueError("邮件配置字段无效")
    v = dict(settings)
    email_address(v["address"])
    if store.config()["role"] == "hub" and v["address"].lower() != RECIPIENT:
        raise ValueError("汇集主机必须使用固定收件邮箱")
    expected = store.get("enrolled_sender")
    if expected and v["address"].lower() != expected.lower():
        raise ValueError("发件邮箱与接入登记不一致")
    for key in ("smtp_host", "imap_host"):
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", v.get(key, "")):
            raise ValueError("邮件服务器无效")
    for key, value in (("smtp_port", 465), ("imap_port", 993)):
        v[key] = int(v.get(key, value))
        if not 1 <= v[key] <= 65535:
            raise ValueError("邮件端口无效")
    vault.set("mail:" + store.config()["device_id"], password)
    store.set("mail", v)
    store.set("registration_pending", True)
    return {k: v[k] for k in v}

def sign(payload, key):
    return hmac.new(bytes.fromhex(key), encoded(payload).encode(), hashlib.sha256).hexdigest()

def packet(store, vault, target, kind, events=None, ack=None):
    cfg = store.config()
    if not peer(store, target) or not peer(store, target)["enabled"]:
        raise ValueError("设备未登记或已撤销")
    payload = {"protocol": PROTOCOL, "id": uuid.uuid4().hex, "from": cfg["device_id"], "to": target, "at": now(), "kind": kind, "events": events or [], "ack": ack or []}
    result = {"payload": payload, "signature": sign(payload, vault.get("peer:" + target))}
    if len(encoded(result).encode()) > MAX_PACKET:
        raise ValueError("单个数据包超限")
    return result

def queue_packet(store, value, c=None):
    if c is None:
        with store.connect() as conn: return queue_packet(store, value, conn)
    c.execute("INSERT OR IGNORE INTO batches(id,body,status) VALUES(?,?,'queued')", (value["payload"]["id"], encoded(value)))

def queue_incremental(store, vault, heartbeat=False):
    cfg = store.config()
    targets = [p for p in peers(store) if p["enabled"]]
    if not targets:
        raise ValueError("尚未完成设备接入")
    if cfg["role"] == "hub":
        return 0  # Received reports never forward to collectors.
    target = targets[0]["device_id"]
    from .collectors import coverage_snapshot
    health = {"kind": "source", "body": coverage_snapshot(store)}
    from .usage_report import build, portable
    health['body']['usage_summary'] = portable(build(store))
    if len(encoded(health).encode()) > min(BATCH_BUDGET, 250_000):
        raise ValueError('任务用量汇总超过单条附件限额，未推进发送游标')
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        cursor = store.get("outgoing_seq", 0, c)
        rows = c.execute("SELECT seq,kind,body FROM facts WHERE local=1 AND seq>? ORDER BY seq", (cursor,)).fetchall()
        chunks, chunk, size = [], [], 0
        if rows or heartbeat:
            chunk = [health]; size = len(encoded(health).encode())
        excluded = set(store.get("excluded_usage_sessions", [], c))
        for r in rows:
            body = json.loads(r["body"])
            if r["kind"] == "usage" and body.get("tool") == "codex" and body.get("session_id") in excluded: continue
            item = {"kind": r["kind"], "body": light(r["kind"], body)}
            n = len(encoded(item).encode())
            if n > BATCH_BUDGET:
                raise ValueError("单条轻量记录过大，未推进发送游标")
            if chunk and (size + n > BATCH_BUDGET or len(chunk) >= 500):
                chunks.append(chunk); chunk, size = [], 0
            chunk.append(item); size += n
        if chunk: chunks.append(chunk)
        for events in chunks:
            queue_packet(store, packet(store, vault, target, "report", events), c)
        if rows:
            store.set("outgoing_seq", rows[-1]["seq"], c)
    return len(chunks)

def receive(store, vault, value, sender):
    if not isinstance(value, dict) or set(value) != {"payload", "signature"} or len(encoded(value).encode()) > MAX_PACKET:
        raise ValueError("附件格式或大小不符")
    p = value["payload"]
    if not isinstance(p, dict) or set(p) != {"protocol", "id", "from", "to", "at", "kind", "events", "ack"} or p["protocol"] != PROTOCOL:
        raise ValueError("协议版本或字段不支持")
    for k in ("id", "from", "to"): identifier(p[k])
    parse_time(p["at"])
    cfg = store.config(); remote = peer(store, p["from"])
    if p["to"] != cfg["device_id"] or not remote or not remote["enabled"] or parseaddr(sender)[1].lower() != remote["address"].lower():
        raise ValueError("来源、收件设备或授权不符")
    if not hmac.compare_digest(str(value["signature"]), sign(p, vault.get("peer:" + p["from"]))):
        raise ValueError("签名校验失败")
    if p["kind"] not in {"report", "registration", "ack"} or not isinstance(p["events"], list) or len(p["events"]) > 500 or not isinstance(p["ack"], list) or len(p["ack"]) > 500:
        raise ValueError("批次类型或数量无效")
    if p["kind"] == "ack" and p["events"] or p["kind"] != "ack" and p["ack"]:
        raise ValueError("回执不能携带工作记录")
    if p["kind"] != "ack" and cfg["role"] != "hub":
        raise ValueError("采集端不能接收远端工作记录")
    if p["kind"] == "registration" and p["events"]:
        raise ValueError("注册测试不携带业务数据")
    h, added = digest(p), 0
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        old = c.execute("SELECT hash FROM received WHERE id=?", (p["id"],)).fetchone()
        if old and old[0] != h: raise ValueError("同批次内容冲突")
        if not old:
            for event in p["events"]:
                if not isinstance(event, dict) or set(event) != {"kind", "body"}:
                    raise ValueError("记录结构无效")
                body = event["body"]
                if not isinstance(body, dict) or body.get("device_id") != p["from"]:
                    raise ValueError("记录设备来源不符")
                if event["kind"] == "work" and body.get("projection") != "light-v1":
                    raise ValueError("只接收轻量工作日志")
                if event["kind"] == "work":
                    if any(not isinstance(body.get(k), str) for k in ("work_id", "tool", "project", "title", "stage")):
                        raise ValueError("工作日志缺少必要字段")
                if event["kind"] == "source":
                    if not isinstance(body.get("sources"), list) or not isinstance(body.get("missing_worklogs"), list) or len(body["sources"]) > 100 or len(body["missing_worklogs"]) > 100:
                        raise ValueError("采集覆盖状态无效")
                if event["kind"] == "usage":
                    if not isinstance(body.get("usage"), dict) or not body.get("request_key"):
                        raise ValueError("用量来源与口径缺失")
                    if any(v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0) for v in body["usage"].values()):
                        raise ValueError("用量数值无效")
                    previous = c.execute("SELECT body FROM facts WHERE kind='usage' AND id=?", (body["id"],)).fetchone()
                    if previous:
                        previous = json.loads(previous[0])
                        if previous["usage"] != body["usage"] or previous["request_key"] != body["request_key"]:
                            raise ValueError("同一用量ID内容冲突")
                        store.set("usage_observation:" + p["from"] + ":" + body["id"], {"device_id": p["from"], "at": now(), "duplicate": True}, c)
                        continue
                added += int(store.insert(event["kind"], body, local=False, c=c))
            for ack in p["ack"]:
                if set(ack) != {"batch_id", "stage"} or ack["stage"] not in {"verified", "imported"}:
                    raise ValueError("回执结构无效")
                out = c.execute("SELECT body FROM batches WHERE id=?", (ack["batch_id"],)).fetchone()
                if out and json.loads(out[0])["payload"]["to"] == p["from"]:
                    c.execute("UPDATE batches SET status=?,error='' WHERE id=?", (ack["stage"], ack["batch_id"]))
            c.execute("INSERT INTO received VALUES(?,?,?)", (p["id"], h, now()))
            c.execute("INSERT INTO received_payloads VALUES(?,?)", (p["id"], encoded(value)))
        # Re-ACK duplicate reports in case a prior receipt was lost. ACKs never ACK.
        if p["kind"] != "ack":
            ack_id = "ack-" + p["id"]
            if not c.execute("SELECT 1 FROM batches WHERE id=?", (ack_id,)).fetchone():
                # Phase 1 receiver storage is not the enterprise dashboard.
                # A future dashboard bridge may separately acknowledge 'imported'.
                receipt = packet(store, vault, p["from"], "ack", ack=[{"batch_id": p["id"], "stage": "verified"}])
                receipt["payload"]["id"] = ack_id
                receipt["signature"] = sign(receipt["payload"], vault.get("peer:" + p["from"]))
                queue_packet(store, receipt, c)
            elif old:
                c.execute("UPDATE batches SET status='queued' WHERE id=?", (ack_id,))
        remote["last_received_at"] = now(); remote["last_batch"] = p["id"]
        save_peer(store, remote, c)
    return {"batch_id": p["id"], "duplicate": bool(old), "added": added, "status": "verified", "dashboard_imported": False}

def mail_message(store, value):
    cfg, p = store.config(), value["payload"]
    remote = peer(store, p["to"])
    mail = store.get("mail")
    if not mail or not remote or not remote["enabled"]:
        raise ValueError("邮箱或设备接入未配置")
    msg = EmailMessage()
    msg["From"] = mail["address"]
    msg["To"] = RECIPIENT if cfg["role"] == "collector" else remote["address"]
    msg["Subject"] = f"PW-AI-USAGE | {p['kind']} | {cfg['device_id']} | {p['id']}"
    msg["Message-ID"] = f"<{p['id']}@pw-ai-usage.local>"
    msg["X-Pw-Ai-Usage"] = PROTOCOL
    works = [e["body"] for e in p["events"] if e["kind"] == "work"]
    from .usage_report import summary_markdown
    usage_text = '\n'.join(summary_markdown(e['body']['usage_summary']) for e in p['events']
                           if e['kind'] == 'source' and e['body'].get('usage_summary'))
    timestamps = sorted(e["body"]["at"] for e in p["events"])
    interval = f"本批记录范围：{timestamps[0]} 至 {timestamps[-1]}" if timestamps else "注册、回执或运行心跳，无新增记录"
    msg.set_content(f"Pw-Ai Usage Monitor\n{interval}\n本批{len(p['events'])}条；是增量区间，不是全天累计。\n" + "".join(markdown(w, True) for w in works) + usage_text)
    msg.add_attachment(encoded(value).encode(), maintype="application", subtype="json", filename="pw-ai-usage.signed.json")
    if p["events"]:
        msg.add_attachment(("\n".join(encoded(e) for e in p["events"]) + "\n").encode(), maintype="application", subtype="x-ndjson", filename="records.jsonl")
    if works or usage_text:
        msg.add_attachment("".join(markdown(w, True) for w in works) + usage_text, subtype="markdown", charset="utf-8", filename="worklog-light.md")
    if len(msg.as_bytes()) > MAX_MAIL:
        raise ValueError("完整邮件超限，需缩短单条轻量记录")
    return msg

def send_pending(store, vault, *, smtp_factory=smtplib.SMTP_SSL, at=None):
    if store.get("record_only", False): raise ValueError("当前只记录模式，邮件已暂停")
    at = at or datetime.now(timezone.utc)
    settings = store.get("mail")
    if not settings: raise ValueError("邮箱待配置")
    with store.connect() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM batches WHERE status IN ('queued','failed','sent') ORDER BY rowid")]
    sent = 0
    for row in rows:
        value = json.loads(row["body"])
        # Data is retried until an application receipt; ACKs only retry on SMTP failure.
        delay = timedelta(hours=12) if row["status"] == "sent" else timedelta(minutes=30)
        if row["last_attempt"] and at - parse_time(row["last_attempt"]) < delay:
            continue
        try:
            msg = mail_message(store, value)
            with smtp_factory(settings["smtp_host"], settings["smtp_port"], context=tls_context(), timeout=20) as client:
                client.login(settings["address"], vault.get("mail:" + store.config()["device_id"]))
                client.send_message(msg)
            status, error = ("ack_sent" if value["payload"]["kind"] == "ack" else "sent"), ""
            sent += 1
        except (OSError, smtplib.SMTPException, ValueError, CredentialError):
            status, error = "failed", "邮件发送失败，请检查网络及本机邮箱授权"
        with store.connect() as c:
            c.execute("UPDATE batches SET status=?,attempts=attempts+1,last_attempt=?,error=? WHERE id=?", (status, at.isoformat(), error, row["id"]))
    return sent

def fetch_mail(store, vault, *, imap_factory=imaplib.IMAP4_SSL):
    if store.get("record_only", False): raise ValueError("当前只记录模式，邮件已暂停")
    settings = store.get("mail")
    if not settings: raise ValueError("邮箱待配置")
    cfg = store.config(); added, rejected = 0, 0
    with imap_factory(settings["imap_host"], settings["imap_port"], ssl_context=tls_context(), timeout=20) as inbox:
        inbox.login(settings["address"], vault.get("mail:" + cfg["device_id"]))
        typ, _ = inbox.select("INBOX", readonly=True)
        if typ != "OK": raise ValueError("无法读取收件箱")
        _, validity = inbox.response("UIDVALIDITY")
        marker = str(validity)
        state = store.get("imap_cursor", {})
        cursor = state.get("uid", 0) if state.get("validity") == marker else 0
        typ, data = inbox.uid("search", None, f'(UID {cursor + 1}:* SUBJECT "PW-AI-USAGE")')
        if typ != "OK": raise ValueError("邮件检索失败")
        ids = sorted(int(x) for x in data[0].split() if int(x) > cursor)[:100]
        for uid in ids:
            typ, meta = inbox.uid("fetch", str(uid), "(RFC822.SIZE)")
            if typ != "OK": break
            match = re.search(rb"RFC822.SIZE (\d+)", b" ".join(x for x in meta if isinstance(x, bytes)))
            if not match: break  # malformed metadata is transient, do not lose a UID
            if int(match[1]) > MAX_MAIL:
                rejected += 1
                store.set("mail_rejected:" + str(uid), {"at": now(), "reason": "邮件大小超出接收限制"})
            else:
                typ, raw = inbox.uid("fetch", str(uid), "(BODY.PEEK[])")
                if typ != "OK": break
                blob = next((x[1] for x in raw if isinstance(x, tuple)), None)
                if not blob: break
                try:
                    if len(blob) > MAX_MAIL: raise ValueError("邮件超限")
                    message = email.message_from_bytes(blob, policy=default)
                    parts = [x for x in message.walk() if x.get_filename() == "pw-ai-usage.signed.json"]
                    if len(parts) != 1: raise ValueError("缺少唯一签名附件")
                    content = parts[0].get_payload(decode=True)
                    if not content or len(content) > MAX_PACKET: raise ValueError("附件超限")
                    result = receive(store, vault, json.loads(content), message.get("From", ""))
                    added += result["added"]
                except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                    # Explicit rejection is recorded before moving the cursor.
                    rejected += 1
                    store.set("mail_rejected:" + str(uid), {"at": now(), "reason": "附件、签名、来源或数据校验不通过"})
            store.set("imap_cursor", {"uid": uid, "validity": marker})
    return {"added": added, "rejected": rejected}
