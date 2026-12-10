"""Read only explicitly selected logs. Never export prompts or tool output."""
from __future__ import annotations
import json
import re
from pathlib import Path
from .core import TOOLS, digest, identifier, now, parse_time

def number(raw, key):
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("非法Token字段 " + key)
    return value

def normalize(tool, raw):
    if tool == "codex":
        inp = number(raw, "input_tokens")
        read = number(raw, "cached_input_tokens")
        write = number(raw, "cache_write_input_tokens")
        out = number(raw, "output_tokens")
        reasoning = number(raw, "reasoning_output_tokens")
        total = number(raw, "total_tokens")
    elif tool == "claude":
        uncached = number(raw, "input_tokens")
        read = number(raw, "cache_read_input_tokens")
        write = number(raw, "cache_creation_input_tokens")
        # Anthropic input_tokens excludes read/write cache; Codex includes them.
        inp = None if uncached is None else uncached + (read or 0) + (write or 0)
        out = number(raw, "output_tokens")
        reasoning = number(raw.get("output_tokens_details") or {}, "thinking_tokens")
        total = None if inp is None or out is None else inp + out
    else:
        raise ValueError("该工具尚未验证Token口径")
    if total is None and inp is not None and out is not None:
        total = inp + out
    if inp is not None and read is not None and read > inp:
        raise ValueError("缓存Token超过输入总量")
    return {"input_total_tokens": inp, "cache_read_tokens": read, "cache_write_tokens": write,
            "output_total_tokens": out, "reasoning_tokens": reasoning, "total_tokens": total}

def lines(path):
    # An unfinished final line is retried on the next tick, never consumed.
    with path.open("rb") as handle:
        for ordinal, line in enumerate(handle):
            if not line.endswith(b"\n"):
                break
            if len(line) > 32 * 1024 * 1024:
                if re.search(rb'"type"\s*:\s*"(?:response_item|compacted)"', line[:240]) or re.search(rb'"type"\s*:\s*"(?:response_item|compacted)"\s*}\s*$', line[-240:]): continue
                raise ValueError("非响应事件单行日志过大，需核查")
            try:
                obj = json.loads(line)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError("来源含损坏JSON行") from exc
            if isinstance(obj, dict):
                yield ordinal, obj

def event(tool, source, session, response, at, raw, model, effort, turn, device, accounting):
    parse_time(at)
    normalized = normalize(tool, raw)
    raw_keys = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens_details")
    request_key = tool + ":" + digest([session, response])
    return {"schema": 1, "id": request_key + ":" + digest(normalized)[:20], "request_key": request_key, "device_id": device, "at": at,
            "tool": tool, "source_id": source["id"], "session_id": session, "request_id": response,
            "turn_id": turn, "project": source.get("project", "待归类"), "category": source.get("category", "其他待分类"),
            "model": model or "未知", "effort": effort or None, "usage": normalized,
            "raw_usage": {k: raw[k] for k in raw_keys if k in raw}, "accounting": accounting,
            "coverage": "observed", "provenance": "local_usage_log"}

def codex(path, source, device):
    session = path.stem
    model = effort = turn = None
    detail, fallback, observed = {}, [], set()
    previous = None
    for ordinal, obj in lines(path):
        typ, p = obj.get("type"), obj.get("payload") or {}
        if not isinstance(p, dict):
            continue
        at = obj.get("timestamp")
        if typ == "session_meta":
            session = p.get("session_id") or p.get("id") or session
        elif typ == "turn_context":
            model, effort, turn = p.get("model"), p.get("effort"), p.get("turn_id")
        elif typ == "token_usage_record" and p.get("usage"):
            sid = p.get("session_id") or session
            rid = p.get("response_id")
            if not rid:
                raise ValueError("单次用量缺少response_id，拒绝估算")
            e = event("codex", source, sid, rid, at, p["usage"], p.get("model") or model, effort, p.get("turn_id") or turn, device, "request")
            if e["request_key"] in detail and detail[e["request_key"]]["usage"] != e["usage"]:
                raise ValueError("单次请求用量冲突")
            detail[e["request_key"]] = e
            observed.add(sid)
        elif typ == "event_msg" and p.get("type") == "token_count":
            info = p.get("info") or {}
            cumulative = info.get("total_token_usage")
            if not isinstance(cumulative, dict):
                continue
            counts = {k: number(cumulative, k) for k in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")}
            if previous == counts:
                continue
            if previous and any(counts[k] is not None and previous[k] is not None and counts[k] < previous[k] for k in counts):
                raise ValueError("累计用量发生回退，需核验源格式")
            delta = {k: (counts[k] - (previous.get(k) or 0) if previous else counts[k]) for k in counts if counts[k] is not None}
            # Reasoning may overlap output; never add it a second time.
            rid = "cumulative:" + digest([session, counts])
            fallback.append(event("codex", source, session, rid, at, delta, model, effort, turn, device, "cumulative_delta"))
            previous = counts
            observed.add(session)
    return list(detail.values()) if detail else fallback, observed or {session}

def claude(path, source, device):
    # Assistant content blocks can repeat message.id; keep the last cumulative
    # usage for that request. A subsequent larger version is quarantined rather
    # than silently rewriting already sent facts.
    requests, observed = {}, set()
    for ordinal, obj in lines(path):
        msg = obj.get("message") or {}
        if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            continue
        rid = msg.get("id") or obj.get("requestId")
        if not rid:
            raise ValueError("Claude用量缺少请求标识")
        sid = obj.get("sessionId") or path.stem
        observed.add(sid)
        e = event("claude", source, sid, rid, obj["timestamp"], msg["usage"], msg.get("model"), obj.get("effort") or obj.get("perTurnEffort"), obj.get("parentUuid"), device, "request")
        old = requests.get(e["request_key"])
        if old:
            e["at"] = old["at"]
        requests[e["request_key"]] = e
    return list(requests.values()), observed

def add_source(store, tool, path, project="待归类", category="其他待分类"):
    from .core import CATEGORIES
    if tool not in TOOLS or category not in CATEGORIES:
        raise ValueError("来源工具或类别无效")
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise ValueError("所选来源不存在")
    cfg = store.config()
    source = {"id": "src-" + digest([tool, str(p)])[:20], "tool": tool, "path": str(p), "project": project, "category": category}
    existing = next((s for s in cfg["sources"] if s["id"] == source["id"]), None)
    if existing and existing != source:
        raise ValueError("已登记来源映射不同，请在主机作分类修正，避免重写历史")
    if not existing:
        cfg["sources"].append(source)
        store.set("config", cfg)
    return source

def collect(store):
    cfg, results = store.config(), []
    for source in cfg["sources"]:
        state = {"source_id": source["id"], "tool": source["tool"], "at": now(), "added": 0, "status": "ok", "sessions": []}
        if source["tool"] == "antigravity":
            state.update(status="usage_unavailable", message="已支持规范工作日志；此设备Token来源尚未验证")
            store.set("source:" + source["id"], state)
            results.append(state)
            continue
        try:
            root = Path(source["path"]).resolve()
            if not root.exists():
                raise ValueError("来源不存在或不可读")
            paths = [root] if root.is_file() else root.rglob("*.jsonl")
            sessions = set()
            for path in paths:
                if path.is_symlink() or not path.resolve().is_relative_to(root if root.is_dir() else root.parent):
                    continue
                stat = path.stat()
                key = "scan:" + source["id"] + ":" + digest(str(path))
                fingerprint = [stat.st_size, stat.st_mtime_ns]
                old = store.get(key, {})
                if old.get("fingerprint") == fingerprint:
                    sessions.update(old.get("sessions", []))
                    continue
                reader = codex if source["tool"] == "codex" else claude
                events, seen = reader(path, source, cfg["device_id"])
                with store.connect() as c:
                    c.execute("BEGIN IMMEDIATE")
                    for e in events:
                        prior = c.execute("SELECT body FROM facts WHERE kind='usage' AND id=?", (e["id"],)).fetchone()
                        if prior:
                            prior = json.loads(prior[0])
                            # Same billing request copied to another source path:
                            # retain first attribution; do not multiply its tokens.
                            if prior["usage"] != e["usage"]:
                                raise ValueError("已采请求的用量变化，需核验；未改写历史")
                            continue
                        latest_key = "usage_latest:" + e["request_key"]
                        previous = store.get(latest_key, c=c)
                        if previous and any(v is not None and previous.get(k) is not None and v < previous[k] for k, v in e["usage"].items()):
                            raise ValueError("请求用量回退，需人工核对")
                        state["added"] += int(store.insert("usage", e, c=c))
                        store.set(latest_key, e["usage"], c)
                    store.set(key, {"fingerprint": fingerprint, "sessions": sorted(seen)}, c)
                sessions.update(seen)
            state["sessions"] = sorted(sessions)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            state.update(status="error", message=str(exc)[:300])
        store.set("source:" + source["id"], state)
        results.append(state)
    return results

def coverage(store):
    work = [r["body"] for r in store.facts("work")]
    linked = {(r["tool"], r.get("session_id")) for r in work if r.get("session_id") and r["stage"] != "begin"}
    discovered = {(r["body"]["tool"], r["body"].get("session_id")) for r in store.facts("usage")}
    for source in store.config()["sources"]:
        discovered.update((source["tool"], session) for session in store.get("source:" + source["id"], {}).get("sessions", []))
    excluded = set(store.get('excluded_usage_sessions', []))
    discovered = {(tool, sid) for tool, sid in discovered if not (tool == 'codex' and sid in excluded)}
    missing = discovered - linked
    with store.connect() as c:
        checks = [json.loads(r[0]) for r in c.execute("SELECT value FROM settings WHERE key LIKE 'log_check:%'")]
    missing.update((r["tool"], r["session_id"]) for r in checks if r["status"] == "待补")
    formats = {}
    for row in store.facts("usage"):
        e = row["body"]
        formats.setdefault((e["tool"], e["session_id"]), set()).add(e["accounting"])
    mixed = [{"tool": t, "session_id": s, "status": "部分覆盖：仅计独立请求，累计格式保留待核对"} for (t, s), v in formats.items() if "request" in v and "cumulative_delta" in v]
    from .activity import overview
    activity = overview(store)
    return {"activity": activity, "missing_worklogs": [{"tool": t, "session_id": s, "status": "待补"} for t, s in sorted(missing) if s],
            "mixed_accounting": mixed,
            "sources": [store.get("source:" + s["id"], {"source_id": s["id"], "status": "not_collected"}) for s in store.config()["sources"]],
            "note": "仅统计已登记来源；无Token记录不代表零用量，未发现会话不代表全量覆盖"}

def coverage_snapshot(store):
    """Bounded telemetry for the hub; excludes local paths and raw transcripts."""
    import uuid
    value = coverage(store)
    sources = [{k: v for k, v in s.items() if k in {"source_id", "tool", "at", "status", "added"}} for s in value["sources"]]
    return {"schema": 1, "id": "health-" + uuid.uuid4().hex, "device_id": store.config()["device_id"], "at": now(),
            "sources": sources[:100], "source_count": len(sources), "missing_worklog_count": len(value["missing_worklogs"]),
            "missing_worklogs": value["missing_worklogs"][:100], "mixed_accounting": value["mixed_accounting"][:100],
            "mixed_accounting_count": len(value["mixed_accounting"]), "note": value["note"]}

def effective_usage(store):
    """Each billable request contributes its latest monotonic usage snapshot once."""
    groups = {}
    excluded = set(store.get("excluded_usage_sessions", []))
    for row in store.facts("usage"):
        e = row["body"]; key = e.get("request_key", e["id"])
        if e["tool"] == "codex" and e.get("session_id") in excluded: continue
        old = groups.get(key)
        if old is None or (e["usage"].get("total_tokens") or 0) > (old["usage"].get("total_tokens") or 0):
            groups[key] = e
    # Prefer detailed requests when a new source format appears for a session
    # previously captured using cumulative fallback, without deleting old facts.
    detailed = {(e["tool"], e["session_id"]) for e in groups.values() if e["accounting"] == "request"}
    return [e for e in groups.values() if e["accounting"] != "cumulative_delta" or (e["tool"], e["session_id"]) not in detailed]
