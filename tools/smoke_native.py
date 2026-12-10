"""Exercise a built native executable using only explicitly isolated synthetic data."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess


def smoke(executable, work):
    executable, work = Path(executable).resolve(), Path(work).resolve()
    if work.exists():
        raise ValueError("Smoke directory must be new; existing data is never overwritten")
    work.mkdir(parents=True)
    data = work / "monitor"
    codex = work / "synthetic-codex"
    sessions = codex / "sessions"
    sessions.mkdir(parents=True)
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    folder = str(work / "合成项目")
    session = "native-smoke-session"

    def row(kind, payload):
        return {"type": kind, "timestamp": stamp, "payload": payload}

    rows = [
        row("session_meta", {"id": session, "cwd": folder}),
        row("event_msg", {"type": "task_started", "turn_id": "turn-1"}),
        row("turn_context", {"turn_id": "turn-1", "cwd": str(work / "temporary-worktree")}),
        row("token_usage_record", {"session_id": session, "turn_id": "turn-1", "response_id": "synthetic-request-1", "model": "fixture-model", "usage": {
            "input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 10, "reasoning_output_tokens": 3, "total_tokens": 110}}),
        row("event_msg", {"type": "task_complete", "turn_id": "turn-1", "last_agent_message": "合成样本验证结束"}),
        row("event_msg", {"type": "task_started", "turn_id": "turn-2"}),
        row("turn_context", {"turn_id": "turn-2", "cwd": folder}),
        row("event_msg", {"type": "task_complete", "turn_id": "turn-2", "last_agent_message": "此轮故意不写详细日志以验证待补"}),
    ]
    source = sessions / ("rollout-" + session + ".jsonl")
    source.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    receipts = []

    def run(*args, payload=None):
        result = subprocess.run([str(executable), "--home", str(data), *args],
                                input=json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                                text=True, encoding="utf-8", capture_output=True, timeout=45)
        if result.returncode:
            raise RuntimeError(f"Native command {args[0]} failed ({result.returncode}): {result.stderr[:500]} {result.stdout[:500]}")
        value = json.loads(result.stdout)
        receipts.append({"action": args[0], "returncode": result.returncode})
        return value

    run("init", "--name", "隔离原生包验收")
    assert run("record-mode", "--enabled", "yes")["record_only"] is True
    run("observe-codex", "--path", str(codex), "--since", stamp)
    base = {"work_id": "native-smoke", "tool": "codex", "project": "合成业务标签", "title": "原生包记录验证",
            "category": "软件开发", "session_id": session, "turn_id": "turn-1"}
    begin = {**base, "id": "native-smoke-begin", "stage": "begin", "goal": "验证隔离原生包记录", "next_action": "保存合成结果"}
    finish = {**base, "id": "native-smoke-finish", "stage": "finish", "summary": "仅合成验收样本",
              "result": "创建本轮隔离记录", "verification": "供测试程序核查回执与文件，非真实业务验收", "next_action": "无"}
    for record in (begin, finish, finish):
        assert run("append", "--input", "-", payload=record)["recorded"] is True
    first = run("record-tick")
    second = run("record-tick")
    assert first["mode"] == second["mode"] == "record_only"
    assert first["mail_attempted"] is second["mail_attempted"] is False
    assert not first["activity"]["issues"] and not second["activity"]["issues"]
    assert second["activity"]["usage_added"] == 0
    with sqlite3.connect(data / "monitor.sqlite3") as conn:
        facts = [(kind, json.loads(body)) for kind, body in conn.execute("SELECT kind,body FROM facts ORDER BY seq")]
    records = [body for kind, body in facts if kind == "work"]
    usage = [body for kind, body in facts if kind == "usage"]
    assert len(records) == 2 and len(usage) == 1
    assert all(r["project_folder_name"] == "合成项目" and r["project_folder_path"] == folder for r in records)
    assert usage[0]["usage"]["total_tokens"] == 110
    assert usage[0]["usage"]["input_total_tokens"] == 100 and usage[0]["usage"]["cache_read_tokens"] == 60
    journals = [p for p in (data / "journals").rglob("AI-作业日志.md")]
    assert len(journals) == 1 and "合成项目" in journals[0].read_text(encoding="utf-8")
    assert "合成项目" in (data / "journals/01_项目文件夹索引.md").read_text(encoding="utf-8")
    activity = [json.loads(line) for line in (data / "记录查看/逐轮记录.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(activity) == 2
    assert {r["turn_id"]: r["record_status"] for r in activity} == {"turn-1": "已记录", "turn-2": "待补详细记录"}
    for tool in ("codex", "claude", "antigravity"):
        preview = run("integrate", "--tool", tool)
        assert preview["applied"] is False and preview["changes"]
    return {"passed": True, "native_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "work_records": len(records), "usage_events": len(usage), "user_turns": len(activity),
            "idempotent_append": True, "duplicate_collection_added": 0, "project_folder_verified": True,
            "missing_log_detected": True, "mail_attempted": False, "integration_preview_only": True,
            "real_device_scheduler_verified": False, "real_mail_verified": False, "commands": receipts}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--executable", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--output", required=True)
    args = p.parse_args()
    result = smoke(args.executable, args.work)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
