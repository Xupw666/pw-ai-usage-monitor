---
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
