"""Own only this product's login task; never disable OS protections."""
import hashlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from .core import atomic

def command(root):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--home", str(root), "tick"]
    return [sys.executable, "-m", "pw_usage_monitor", "--home", str(root), "tick"]

def specification(root, platform=None):
    platform = platform or sys.platform
    label = "com.pw.ai-usage-monitor." + hashlib.sha256(str(root).encode()).hexdigest()[:12]
    argv = command(root)
    if platform == "darwin":
        log = Path.home() / "Library/Logs/Pw-Ai Usage Monitor" / (label + ".log")
        working = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
        config = {"Label": label, "ProgramArguments": argv, "RunAtLoad": True, "StartInterval": 300,
                  "WorkingDirectory": str(working), "StandardOutPath": str(log), "StandardErrorPath": str(log)}
        return label, plistlib.dumps(config).decode()
    if platform == "win32":
        ns = "http://schemas.microsoft.com/windows/2004/02/mit/task"
        ET.register_namespace("", ns)
        def child(parent, tag, text=None, **attributes):
            node = ET.SubElement(parent, "{" + ns + "}" + tag, attributes)
            if text is not None: node.text = text
            return node
        task = ET.Element("{" + ns + "}Task", {"version": "1.2"})
        triggers = child(task, "Triggers")
        trigger = child(triggers, "LogonTrigger")
        child(trigger, "Enabled", "true")
        repeat = child(trigger, "Repetition")
        child(repeat, "Interval", "PT5M")
        child(repeat, "StopAtDurationEnd", "false")
        principal = child(child(task, "Principals"), "Principal", id="Author")
        child(principal, "UserId", subprocess.check_output(["whoami"], text=True).strip() if sys.platform == "win32" else "TEST\\fixture")
        child(principal, "LogonType", "InteractiveToken")
        child(principal, "RunLevel", "LeastPrivilege")
        settings = child(task, "Settings")
        for k, v in {"MultipleInstancesPolicy": "IgnoreNew", "DisallowStartIfOnBatteries": "false", "StopIfGoingOnBatteries": "false", "StartWhenAvailable": "true", "ExecutionTimeLimit": "PT10M"}.items(): child(settings, k, v)
        action = child(child(task, "Actions", Context="Author"), "Exec")
        child(action, "Command", argv[0])
        child(action, "Arguments", subprocess.list2cmdline(argv[1:]))
        child(action, "WorkingDirectory", str(root))
        return label, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(task, encoding="unicode")
    raise ValueError("首版仅支持macOS和Windows")

def install(store):
    root = store.root
    label, content = specification(root)
    if store.get("record_only", False):
        if sys.platform == "darwin":
            cfg = plistlib.loads(content.encode())
            cfg["ProgramArguments"][-1] = "record-tick"
            # Include the hour boundary on both Beijing and Los Angeles Macs.
            # The calendar date itself always comes from Asia/Shanghai.
            cfg["StartCalendarInterval"] = {"Minute": 0}
            content = plistlib.dumps(cfg).decode()
        elif sys.platform == "win32":
            content = content.replace(" tick</", " record-tick</")
    if sys.platform == "darwin":
        path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
        if path.exists() and plistlib.loads(path.read_bytes()).get("ProgramArguments") not in (command(root), command(root)[:-1] + ["record-tick"]):
            raise ValueError("同名后台任务属于其他安装，未覆盖")
        Path(plistlib.loads(content.encode())["StandardOutPath"]).parent.mkdir(parents=True, exist_ok=True)
        atomic(path, content)
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], check=True, capture_output=True)
    elif sys.platform == "win32":
        path = root / "scheduler.xml"
        atomic(path, content)
        subprocess.run(["schtasks", "/Create", "/TN", label, "/XML", str(path), "/F"], check=True, capture_output=True)
    else:
        raise ValueError("当前平台未支持")
    store.set("scheduler", {"label": label, "installed": True})
    return {"label": label, "interval_seconds": 300, "condition": "用户登录后后台运行；真实重登与唤醒须实测"}

def remove(store):
    cfg = store.get("scheduler")
    if not cfg: return {"removed": False}
    label = cfg["label"]
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
        if path.exists(): path.rename(path.with_suffix(".disabled"))
    elif sys.platform == "win32":
        subprocess.run(["schtasks", "/Delete", "/TN", label, "/F"], check=True, capture_output=True)
    store.set("scheduler", {**cfg, "installed": False})
    return {"removed": True, "data_preserved": True}
