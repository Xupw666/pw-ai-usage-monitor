"""Previewable, reversible user-level adapters; never edits a project AGENTS."""
from __future__ import annotations
import difflib
import json
import os
import shlex
import sys
from pathlib import Path
from .core import atomic, digest, now

NAME = "pw-ai-usage-monitor"
RULE = """# Pw-Ai Usage Monitor 工作记录

对已启用 Pw-Ai Usage Monitor 的本机作业：在开始时登记目标，在每轮有实质工作的回复结束前调用 pw-ai-usage-monitor Skill 写入本轮记录。覆盖开发、研究、摸索、制图和文档工作。阶段完成、受阻、失败分别记录；同一事项沿用 work_id。仅填写可观察过程、判断依据、结果、验证、风险和下一步，不写内部推理，不估算 Token，不抄完整聊天或凭据。现有 TASK 治理和人工验收独立执行。本机权限禁止落盘时如实标记未记录，不绕过限制；不要声称已记。日志成功以记录程序回执为准。此规则只增加作业记录，不授权额外业务修改或发邮件。
"""

SKILL = """---
name: pw-ai-usage-monitor
description: "Record substantial AI work on enrolled devices: development, design, research, exploratory discussion and documents. Append a structured local journal with goals, outcomes, verification and recovery evidence; diagnose the separately configured background email collector. Does not replace project TASK governance or authorize business changes."
---

# Pw-Ai Usage Monitor

只对已初始化的本机运行目录落日志。每轮有实质工作都记录，包括有结论的只读研究；闲聊不强制。原项目 TASK 和治理技能保持独立。

1. 开始事项时生成稳定 `work_id`，调用记录器 `begin`。同一事项后续继续沿用。
2. 阶段完成、失败、受阻或本轮答复结束前，调用 `append` / `finish`。同次提交重试沿用 `id`；修正用新 `id` 加 `revision_of`。
3. 只生成本轮增量，不反复读历史存档。程序自动生成双时区、本地详细MD、轻量MD和结构化记录，不另写第二份摘要。
4. 如已有相同轮次的规范工作记录，引用并补必要差异，不重复制造工作事项。

## 调用

通过 `scripts/record.py` 调用随包本地程序。将 JSON 通过标准输入传入，不把敏感正文拼接到shell命令中。

必要字段：`id`、`work_id`、`tool`（codex/claude/antigravity）、`project`、`title`、`stage`（begin/progress/finish/blocked/failed/cancelled/correction）。
关联：可得时填写 `session_id`、`turn_id`；未知留空，不编造。
正文：`goal`、`summary`、`actions`列表、`decisions`、`result`、`verification`、`risks`、`blocker`、`next_action`、`artifacts`列表、`files`列表。
分类：`category` 使用软件开发/制图设计/研发工艺/摸索对话/企业管理/文档处理/投资研究/知识学习/家庭生活/其他待分类，`tags`可选。
Git：`git`可包含branch、commit、restore_point、rollback、recovery_verification；仅有日志不代表代码可恢复。

机器自动填写设备、时间和采集数据。不要提交Token、费用或估算工时。软件验证、AI报告完成与人工验收分别叙述，不能自动标记业务验收。

## 失败与边界

凭据、完整聊天、源码和业务原件不写入待同步字段。轻量版由程序提取，不能以自动遮蔽替代保密判断。
程序失败仅重试一次；仍失败向用户说明漏记，不影响停止请求，不无限循环。没有可写权限或处于禁止写入的模式时不绕过限制。
技能不负责等待发送时间，不主动向其他收件人发送。邮件仅由用户配置后的操作系统后台任务发送至固定汇集邮箱。
调度默认北京时间09:00、16:30，洛杉矶自动换算。邮箱授权只在本机配置入口输入；禁止读出或转述系统凭据。
"""

def launcher(store):
    if getattr(sys, "frozen", False): return [sys.executable, "--home", str(store.root)]
    return [sys.executable, "-m", "pw_usage_monitor", "--home", str(store.root)]

def integrate(store, tool, apply=False, with_rules=False, user_home=None):
    home = Path(user_home) if user_home else Path.home()
    if tool == "codex":
        skill_path, rule_path = home / ".codex/skills" / NAME, home / ".codex/AGENTS.md"
    elif tool == "claude":
        skill_path, rule_path = home / ".claude/skills" / NAME, home / ".claude/rules/pw-ai-usage-monitor.md"
    elif tool == "antigravity":
        skill_path, rule_path = home / ".gemini/config/skills" / NAME, home / ".gemini/config/rules/pw-ai-usage-monitor.md"
    else:
        raise ValueError("不支持的工具")
    script = 'import json,subprocess,sys\nfrom pathlib import Path\ncfg=json.loads((Path(__file__).parent/"local-launcher.json").read_text(encoding="utf-8"))\nraise SystemExit(subprocess.call(cfg["argv"]+["append","--input","-"]))\n'
    import subprocess
    args = launcher(store) + ["append", "--input", "-"]
    direct = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
    installed_skill = SKILL + "\n## 本机直接调用\n\n已绑定本机运行目录，可不经过 Python 包装脚本。将 JSON 通过 stdin 传给：\n\n```text\n" + direct + "\n```\n"
    changes = {skill_path / "SKILL.md": installed_skill, skill_path / "scripts/record.py": script,
               skill_path / "scripts/local-launcher.json": json.dumps({"argv": launcher(store)}, ensure_ascii=False, indent=2)}
    if with_rules:
        rule = ("---\ntrigger: always_on\n---\n\n" if tool == "antigravity" else "") + RULE
        if tool == "codex":
            old = rule_path.read_text(encoding="utf-8") if rule_path.exists() else ""
            start, end = "<!-- pw-ai-usage-monitor:start -->", "<!-- pw-ai-usage-monitor:end -->"
            block = start + "\n" + rule + end
            if start in old:
                if end not in old: raise ValueError("已有规则块不完整，不覆盖")
                a, b = old.index(start), old.index(end) + len(end)
                rule = old[:a] + block + old[b:]
            else:
                rule = old.rstrip() + "\n\n" + block + "\n"
        changes[rule_path] = rule
        if tool in {"claude", "antigravity"}:
            hook_script = ('import json,subprocess,sys\nfrom pathlib import Path\n'
                           'cfg=json.loads((Path(__file__).parent/"local-launcher.json").read_text(encoding="utf-8"))\n'
                           'r=subprocess.run(cfg["argv"]+["check-log","--tool",' + repr(tool) + ',"--input","-"],input=sys.stdin.read(),text=True,capture_output=True,timeout=10)\n'
                           'print("{}")\n')
            changes[skill_path / "scripts/check.py"] = hook_script
            args = [sys.executable, str(skill_path / "scripts/check.py")]
            if getattr(sys, "frozen", False):
                args = launcher(store) + ["check-log", "--tool", tool, "--input", "-", "--hook"]
            import subprocess
            hook_command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
            if tool == "claude":
                settings_path = home / ".claude/settings.json"
                settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
                hooks = settings.setdefault("hooks", {}).setdefault("Stop", [])
                owned = {"matcher": "", "hooks": [{"type": "command", "command": hook_command, "timeout": 10}]}
                hooks[:] = [entry for entry in hooks if not any(NAME in h.get("command", "") and ("check.py" in h.get("command", "") or "check-log" in h.get("command", "")) for h in entry.get("hooks", []))]
                hooks.append(owned)
            else:
                settings_path = home / ".gemini/config/hooks.json"
                settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
                settings[NAME] = {"Stop": [{"type": "command", "command": hook_command, "timeout": 10}]}
            changes[settings_path] = json.dumps(settings, ensure_ascii=False, indent=2) + "\n"
    # Only deterministic missing-log checks. No prompt hooks or new model call.
    changes[skill_path / "references/rule-preview.md"] = RULE
    previews = []
    for path, new in changes.items():
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        previews.append({"path": str(path), "changed": old != new, "diff": "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile=str(path), tofile=str(path)))})
    if apply:
        backup = store.root / "integration-backups" / now().replace(":", "-")
        manifest = []
        for path, new in changes.items():
            if path.exists(): atomic(backup / digest(str(path)), path.read_text(encoding="utf-8"))
            manifest.append({"path": str(path), "previous": digest(str(path)) if path.exists() else None, "installed_hash": digest(new)})
            atomic(path, new)
        atomic(backup / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return {"applied": apply, "tool": tool, "rules_enabled": with_rules and apply, "changes": previews,
            "note": "重开工具会话后验证自动调用；安装成功不等于已验证每轮落日志"}

def check_log(store, tool, payload):
    session = payload.get("session_id") or payload.get("conversationId")
    if not session: return {"status": "unknown", "reason": "缺少会话ID，不假定已记"}
    key = "log_check:" + digest([tool, session])
    previous = store.get(key, {})
    found = any(r["body"]["tool"] == tool and r["body"].get("session_id") == session and r["body"]["stage"] != "begin" and r["body"]["at"] > previous.get("at", "") for r in store.facts("work"))
    state = {"session_id": session, "tool": tool, "at": now(), "status": "recorded" if found else "待补"}
    store.set(key, state)
    return state
