# 0.2.1 安装、记录接入与升级

这是独立安装包，不包含任何人的日志、聊天、邮箱授权或已配对设备。先在每台电脑启用记录；邮件可以以后单独配置。安装程序本身不等于已经授权采集。

## 选择安装包

| 电脑 | 文件 |
|---|---|
| Apple Silicon Mac（M 系列） | `pw-ai-usage-monitor-0.2.1-darwin-arm64.zip` |
| Windows x64 | `pw-ai-usage-monitor-0.2.1-win32-AMD64.zip` |
| Intel Mac / 自行运行源码 | `pw-ai-usage-monitor-0.2.1-source.zip`，需要 Python 3.11+ |

仓库是私有的，下载者需要仓库访问权限；也可以由有权限的人将完整安装 ZIP 交给接收者。解压整个 ZIP，不能单独拿出可执行文件。

双击 Mac 的 `安装.command` 或 Windows 的 `安装.cmd`，会安装到当前用户目录并打开本机配置页。没有开发者签名/公证；系统阻止时按系统正常批准流程处理，不关闭安全保护。版本分别保留，安装不会删除旧日志。

## 新电脑：先只记录 Codex，不配置邮箱

以下步骤只用于尚未配置的设备。已有设备先看后面的升级说明。打开解压后的 `pw-ai-usage-monitor` 文件夹中的终端；确认要采集当前用户的 Codex 会话，从本次启用时间开始。普通 ChatGPT 网页、手机聊天和其他电脑不在范围内。

Mac 终端：

```sh
PW_MONITOR_INSTALL=$(./runtime/pw-ai-usage-monitor install-local)
PW_MONITOR_EXE=$(printf '%s' "$PW_MONITOR_INSTALL" | /usr/bin/plutil -extract executable raw -o - -)
"$PW_MONITOR_EXE" init --name "我的Mac"
"$PW_MONITOR_EXE" record-mode --enabled yes
PW_MONITOR_SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
"$PW_MONITOR_EXE" observe-codex --path "$HOME/.codex" --since "$PW_MONITOR_SINCE"
"$PW_MONITOR_EXE" integrate --tool codex --with-rules
```

Windows PowerShell：

```powershell
$PwMonitorInstall = (& .\runtime\pw-ai-usage-monitor.exe install-local | ConvertFrom-Json)
$PwMonitorExe = $PwMonitorInstall.executable
& $PwMonitorExe init --name $env:COMPUTERNAME
& $PwMonitorExe record-mode --enabled yes
$PwMonitorSince = [DateTimeOffset]::UtcNow.ToString('o')
& $PwMonitorExe observe-codex --path (Join-Path $env:USERPROFILE '.codex') --since $PwMonitorSince
& $PwMonitorExe integrate --tool codex --with-rules
```

最后一条只预览 Skill 和用户级规则差异。确认后再执行下列相应平台命令；程序会备份原配置，不覆盖项目目录里的 AGENTS.md。

Mac：

```sh
"$PW_MONITOR_EXE" integrate --tool codex --with-rules --apply
"$PW_MONITOR_EXE" install-scheduler
"$PW_MONITOR_EXE" record-tick
```

Windows PowerShell：

```powershell
& $PwMonitorExe integrate --tool codex --with-rules --apply
& $PwMonitorExe install-scheduler
& $PwMonitorExe record-tick
```

如果 Codex 数据目录不是默认 `.codex`，将上述路径替换为该电脑实际目录。启动时间之前的历史不因这些命令自动导入。重开 Codex 会话，完成一个简短任务，核对开始/结果记录及程序的 `recorded=true` 回执。

当前网页配置页仍侧重邮件接入，只记录模式使用上述命令配置。不要为了使用日志而填写邮箱密码。

## 日志位置与验证

未传 `--home` 时，Mac 数据目录是 `~/Library/Application Support/Pw-Ai Usage Monitor`，Windows 是 `%LOCALAPPDATA%\Pw-Ai Usage Monitor`。若已有自定义运行目录，以原配置为准。

- `记录查看/00_记录总览.md`：聊天和轮次活动。
- `记录查看/待补清单.md`：缺失、失败或字段待补状态。
- `journals/00_项目日志索引.md`：各项目详细、轻量和归档日志。
- `journals/01_项目文件夹索引.md`：按实际项目文件夹查看。
- `monitor.sqlite3`：本机结构化事实和队列；不是可随安装包分发的文件。

验收清单：

1. 新任务能产生 begin 和结果记录；验证状态与真实执行一致。
2. 项目文件夹名和路径正确，临时工作目录另列。
3. 详细版、轻量版对应同一记录 ID；重复采集不增加同一请求用量。
4. `record-tick` 回执为 `mode=record_only`、`mail_attempted=false`。
5. 等至少5分钟核对后台新增；再分别测试退出工具、重新登录与唤醒。

后台活动记录不能替代详细日志。Codex 长会话产生续接文件时，0.2.1 部分主动日志的轮次关联仍可能需要核对；查看活动记录和待补清单，不把“待补”直接解释为原始数据丢失。

## 已有设备升级

1. 记下当前实际运行目录，并对该目录做完整备份；数据库运行中使用 SQLite backup 方法，不能只复制正在写入的主文件。
2. 使用旧程序对该目录执行 `--home <原运行目录> remove-scheduler`，保留旧程序和数据。
3. 安装新包。后续每条命令继续带 `--home <原运行目录>`，不要重新初始化一套空目录或重复配对。
4. 对原已使用的工具重新 `integrate --tool <工具> --with-rules` 预览，再加 `--apply`，让 Skill 指向新程序。不要擅自增加其他工具的 hooks。
5. 原本只记录的设备保持 `record-mode --enabled yes`；运行 `record-tick` 核对原记录、项目索引和待补清单，再执行 `install-scheduler`。
6. 核对原始记录数、队列、配对和配置；新增记录应成功。回退只切换程序和调度，保留升级后日志，不能直接用旧数据库覆盖新记录。

如果升级设备使用自定义路径、多个采集端或汇集主机角色，需要逐个核对实际目录，不套用新电脑的默认路径示例。

## Claude Code、Antigravity 和邮件

包内提供三种工具的 Skill 模板。安装时通过配置页或 `integrate` 预览并绑定接收电脑自己的路径；不能直接复制他人已经绑定个人路径的 Skill。

Claude/Antigravity 的结束检查和本机数据格式仍需对应工具实测；Antigravity 无可靠用量时显示不可获取。它们不是 Codex 的自动发现范围。

邮件阶段再进行每设备配对和发件授权，固定汇集邮箱为 `joxupw@gmail.com`。密码仅在该电脑系统凭据库保存，不写进本说明或 GitHub。真实邮件收发、Windows 员工电脑后台、Antigravity 实机和企业看板尚未完成验收。

## 文件校验

Release 的 `SHA256SUMS.txt` 校验下载 ZIP。解压包中的 `manifest.json` 校验逐个文件。Mac 可用 `shasum -a 256 <ZIP>`；Windows 可用 `Get-FileHash <ZIP> -Algorithm SHA256`。

0.1.0 旧 Release 保留；0.2.1 作为候选预发布交付，不将 CI 构建通过等同于接收电脑已验收。
