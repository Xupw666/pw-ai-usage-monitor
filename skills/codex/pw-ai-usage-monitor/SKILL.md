---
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
