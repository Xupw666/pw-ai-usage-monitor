"""Small local command surface. Secrets are prompted, never command arguments."""
import argparse
import getpass
import json
import socket
import sys
from pathlib import Path
from .core import Store, default_home, encoded, atomic, write_work, export_journals
from .secrets import Vault, CredentialError

def read_json(path):
    if path == "-": return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))

def main(argv=None):
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="pw-ai-usage-monitor")
    p.add_argument("--home", type=Path, default=default_home())
    sub = p.add_subparsers(dest="action", required=True)
    q = sub.add_parser("init"); q.add_argument("--name", default=socket.gethostname()); q.add_argument("--role", choices=["collector", "hub"], default="collector")
    for name in ("begin", "append", "finish"):
        q = sub.add_parser(name); q.add_argument("--input", required=True, help="JSON file or - for stdin")
    q = sub.add_parser("source-add"); q.add_argument("--tool", required=True, choices=["codex", "claude", "antigravity"]); q.add_argument("--path", required=True); q.add_argument("--project", default="待归类"); q.add_argument("--category", default="其他待分类")
    q = sub.add_parser("enroll"); q.add_argument("--device-id", required=True); q.add_argument("--email", required=True); q.add_argument("--name", required=True); q.add_argument("--output", type=Path, required=True)
    q = sub.add_parser("enroll-import"); q.add_argument("--input", required=True)
    q = sub.add_parser("mail-config"); q.add_argument("--input", required=True)
    q = sub.add_parser("record-mode"); q.add_argument("--enabled", choices=["yes", "no"], required=True)
    q = sub.add_parser("observe-codex"); q.add_argument("--path", type=Path, required=True); q.add_argument("--since", required=True)
    q = sub.add_parser("schedule"); q.add_argument("times", nargs=2)
    q = sub.add_parser("setup"); q.add_argument("--port", type=int, default=18851); q.add_argument("--open-browser", action="store_true")
    q = sub.add_parser("install-local"); q.add_argument("--open-setup", action="store_true")
    sub.add_parser("hub-local-collector")
    q = sub.add_parser("device-state"); q.add_argument("--device-id", required=True); q.add_argument("--enabled", choices=["yes", "no"], required=True)
    q = sub.add_parser("integrate"); q.add_argument("--tool", required=True, choices=["codex", "claude", "antigravity"]); q.add_argument("--apply", action="store_true"); q.add_argument("--with-rules", action="store_true")
    q = sub.add_parser("check-log"); q.add_argument("--tool", required=True); q.add_argument("--input", default="-"); q.add_argument("--hook", action="store_true")
    q = sub.add_parser("receive-file"); q.add_argument("--input", required=True); q.add_argument("--sender", required=True)
    for name in ("status", "collect", "tick", "record-tick", "send-now", "receive", "export", "install-scheduler", "remove-scheduler"):
        sub.add_parser(name)
    args = p.parse_args(argv)
    try:
        store = Store(args.home)
        vault = Vault(store.get("credential_scope", str(store.root)))
        action = args.action
        if action == "install-local":
            from .install import install_local
            result = install_local()
            if args.open_setup:
                import subprocess
                print(json.dumps(result, ensure_ascii=False), flush=True)
                return subprocess.call([result["executable"], "--home", str(args.home), "setup", "--open-browser"])
        elif action == "init": result = store.init(args.name, args.role)
        elif action == "hub-local-collector":
            from .host import local_collector
            child, child_vault = local_collector(store, vault)
            result = {"home": str(child.root), "device_id": child.config()["device_id"], "mail_configured": bool(child.get("mail"))}
        elif action == "device-state":
            from .transport import peer, save_peer
            value = peer(store, args.device_id)
            if not value: raise ValueError("未找到已登记设备")
            value["enabled"] = args.enabled == "yes"; save_peer(store, value)
            result = {"device_id": args.device_id, "enabled": value["enabled"]}
        elif action in {"begin", "append", "finish"}:
            raw = read_json(args.input)
            raw.setdefault("stage", {"begin": "begin", "append": "progress", "finish": "finish"}[action])
            record = write_work(store, raw)
            result = {"recorded": True, "id": record["id"], "work_id": record["work_id"], "at": record["at"]}
        elif action == "source-add":
            from .collectors import add_source
            result = add_source(store, args.tool, args.path, args.project, args.category)
        elif action == "enroll":
            from .transport import enroll
            if args.output.exists(): raise ValueError("接入文件已存在，不覆盖")
            data = enroll(store, vault, args.device_id, args.email, args.name)
            atomic(args.output, encoded(data)); result = {"saved": str(args.output), "private": True, "note": "接入文件含设备密钥，只交给对应设备，不上传GitHub"}
        elif action == "enroll-import":
            from .transport import import_enrollment
            import_enrollment(store, vault, read_json(args.input)); result = {"paired": True}
        elif action == "mail-config":
            from .transport import configure_mail
            result = configure_mail(store, vault, read_json(args.input), getpass.getpass("本机邮箱应用专用密码（不回显）："))
            from .runtime import tick
            result = {"configured": True, "test": tick(store, vault)}
        elif action == "record-mode":
            store.set("record_only", args.enabled == "yes")
            result = {"record_only": args.enabled == "yes"}
        elif action == "observe-codex":
            from .activity import configure
            result = configure(store, args.path, args.since)
        elif action == "record-tick":
            from .runtime import record_tick
            result = record_tick(store)
        elif action == "schedule":
            from .runtime import change_schedule
            result = {"beijing_times": change_schedule(store, args.times)}
        elif action in {"collect", "status", "tick"}:
            from .collectors import collect
            from .runtime import status, tick
            result = {"collect": lambda: collect(store), "status": lambda: status(store), "tick": lambda: tick(store, vault)}[action]()
        elif action == "send-now":
            if store.get("record_only", False): raise ValueError("当前只记录模式，邮件已暂停")
            from .transport import queue_incremental, send_pending
            result = {"queued": queue_incremental(store, vault, True), "sent": send_pending(store, vault)}
        elif action == "receive":
            if store.get("record_only", False): raise ValueError("当前只记录模式，邮件已暂停")
            from .transport import fetch_mail, send_pending
            result = fetch_mail(store, vault); result["receipts_sent"] = send_pending(store, vault)
        elif action == "receive-file":
            from .transport import receive
            result = receive(store, vault, read_json(args.input), args.sender)
        elif action == "export": result = {"records": export_journals(store)}
        elif action in {"install-scheduler", "remove-scheduler"}:
            from .scheduler import install, remove
            result = (install if action == "install-scheduler" else remove)(store)
        elif action == "integrate":
            from .integration import integrate
            result = integrate(store, args.tool, args.apply, args.with_rules)
        elif action == "check-log":
            from .integration import check_log
            result = check_log(store, args.tool, read_json(args.input))
            if args.hook: result = {}
        elif action == "setup":
            from .setup import serve
            serve(store, vault, args.port, args.open_browser); return 0
        else: raise ValueError("未知命令")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, OSError, CredentialError) as exc:
        # Do not expose provider exception bodies or configuration credentials.
        from .core import scrub
        print(json.dumps({"error": scrub(str(exc))[:500]}, ensure_ascii=False), file=sys.stderr)
        return 2

if __name__ == "__main__": raise SystemExit(main())
