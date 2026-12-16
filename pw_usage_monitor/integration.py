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
description: "Record substantial AI development, research, exploratory discussion, design and document work on enrolled devices; append goals, observable process, results and evidence. Diagnose activity coverage without replacing project governance."
---

# Pw-Ai Usage Monitor

对本机已启用的作业，在开始时登记目标，每轮有实质工作答复前追加结果；研究、讨论、只读核查也记录。后台按轮次保存可观察活动，不能替代完整作业记录。原项目TASK和人工验收独立。

## 查看记录

在本机采集数据目录下打开 作业日志/AI-作业日志.md。每台设备只显示北京当天的作业，历史存档/AI-YYYYMM-作业日志存档.md 按原日期逐日追加原文。跨日与补记由程序处理，不主动读取历史、不另做月度总结、不手动改写 Markdown。保留事项 ID、原始项目名称和工作内容，不按项目或类别建目录。

## 写入

优先使用下方本机直接调用，JSON从stdin提交。同一事项沿用work_id；同次提交重试沿用id，修正使用新id和revision_of，不覆盖历史。

必须字段：id、work_id、tool（codex/claude/antigravity）、project（实际业务项目，不能都写Monitor）、title、stage（begin/progress/finish/blocked/failed/cancelled/correction）、category。

begin写goal和next_action。非begin写summary、result、verification、next_action；未验证明确写“未验证”，没有下一步写“无”。另按实际填写actions、decisions、risks、blocker、artifacts、files和git恢复依据；不为凑字段编造内容。

程序优先从当前CODEX_THREAD_ID和最近实际轮次自动补session_id/turn_id；确实知道时可传入，未知不要猜。字段含义、结果和验证由当前执行者负责，不以自动发现活动作为完成凭证。

类别：软件开发/制图设计/研发工艺/摸索对话/企业管理/文档处理/投资研究/知识学习/家庭生活/其他待分类。模型和Token由原始来源采集，AI不能估算或提交Token。过程只写可观察操作和判断依据，不写内部推理、完整聊天或凭据。

git可包含branch、commit、restore_point、rollback、recovery_verification；只有日志不代表已建立可用恢复点。软件验证、AI声明与人工验收分开。

## 回执和失败

成功必须看到recorded=true；目录写入失败不能宣称已记。失败仅重试一次，仍失败如实说明，不修改系统权限、不把运行目录改到未知位置。已授权的本机后台会从Codex可观察事件保存活动；可可靠解析的原始规范提交仅在明确写入失败后补录，标明原时间与补录来源；其他内容显示待补，不补造结果。

现有旧聊天可能缓存旧调用路径；重新读取本Skill后用新路径。作业日志从数据库生成。仅在排查漏记时查看本机 status 的逐轮统计。

## 范围

配置为只记录模式时不发送或接收邮件；不在Skill里等待发件时刻。记录权限不授权业务修改、自动验收或发邮件。邮件授权只在本机配置入口输入，不读出系统凭据。只读或沙盒禁止写入时保留失败事实，不绕过限制。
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
