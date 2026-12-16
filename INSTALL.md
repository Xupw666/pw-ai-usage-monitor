# Pw-Ai Usage Monitor 0.3.0 安装与升级

[公开下载页 · v0.3.0-preview.1](https://github.com/Xupw666/pw-ai-usage-monitor/releases/tag/v0.3.0-preview.1)

新设备建议先启用 Codex 只记录模式。作业和用量保存在这台电脑，按北京日期展示当天记录并逐月归档。邮件功能需要另行配对、配置并授权。安装包不包含使用者的日志、聊天、邮箱授权或配对信息。

**这台电脑已经安装过任何版本时，先看[已有设备升级](#已有设备升级)，保留原运行目录、配置和日志。**

## 选择安装包

| 电脑 | 文件 |
|---|---|
| Apple Silicon Mac（M 系列） | `pw-ai-usage-monitor-0.3.0-darwin-arm64.zip` |
| Windows x64 | `pw-ai-usage-monitor-0.3.0-win32-AMD64.zip` |
| Intel Mac / 自行运行源码 | `pw-ai-usage-monitor-0.3.0-source.zip`，需要 Python 3.11+ |

在公开下载页的 Assets 中选上表对应文件和 `SHA256SUMS.txt`，先[核对 SHA-256](#文件校验)再完整解压。源码方式请用上表的 source.zip，在独立 Python 3.11+ 虚拟环境中执行 `python -m pip install .`，后续直接使用该环境内的 `pw-ai-usage-monitor`，跳过仅适用于原生包的 `install-local`。请保留该环境以供后台任务调用。

使用下面的只记录命令时无需双击安装脚本。若要打开图形配置页，可双击 Mac 的 `安装.command` 或 Windows 的 `安装.cmd`，会安装到当前用户目录并打开本机配置页。没有开发者签名/公证；系统阻止时按系统正常批准流程处理，不关闭安全保护。版本分别保留，安装不会删除旧日志。

## 新电脑只记录 Codex

以下步骤只用于尚未配置的设备。已有设备先看后面的升级说明。打开解压后的 `pw-ai-usage-monitor` 文件夹中的终端；确认要采集当前用户的 Codex 会话，从本次启用时间开始。涵盖该用户各项目的 Codex 会话，含旧会话里新产生的轮次。普通 ChatGPT 网页、手机聊天和其他电脑不在范围内。请先确认本机 Codex 用户目录已有 `sessions` 子目录。以下每条命令均需检查执行结果，遇到失败先处理原因。

Mac 终端：

```sh
PW_MONITOR_INSTALL=$(./runtime/pw-ai-usage-monitor install-local) || echo '安装失败，请停止后续操作'
PW_MONITOR_EXE=$(printf '%s' "$PW_MONITOR_INSTALL" | /usr/bin/plutil -extract executable raw -o - -)
"$PW_MONITOR_EXE" init
"$PW_MONITOR_EXE" record-mode --enabled yes
PW_MONITOR_SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
"$PW_MONITOR_EXE" observe-codex --path "$HOME/.codex" --since "$PW_MONITOR_SINCE"
"$PW_MONITOR_EXE" integrate --tool codex --with-rules
```

Windows PowerShell：

```powershell
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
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

如会话目录不是默认的 `.codex`，请为 `observe-codex` 指定含 `sessions` 的实际路径。0.3.0 的 `integrate` 默认写入用户主目录下的 `.codex`，自定义配置目录时先核对预览的写入位置和实际加载位置。启动时间之前的历史不因这些命令自动导入。重开 Codex 会话，完成一个简短任务，核对开始/结果记录及程序的 `recorded=true` 回执。

当前网页配置页仍侧重邮件接入，只记录模式使用上述命令配置。不要为了使用日志而填写邮箱密码。

## 日志位置与验证

未传 `--home` 时，Mac 数据目录是 `~/Library/Application Support/Pw-Ai Usage Monitor`，Windows 是 `%LOCALAPPDATA%\Pw-Ai Usage Monitor`。若已有自定义运行目录，以原配置为准。

- 在采集端数据目录打开 `作业日志/AI-作业日志.md`。同机同时作为汇集端时，采集端通常在主目录下的 `local-collector`。
- `作业日志/历史存档/AI-YYYYMM-作业日志存档.md` 逐日追加。以 Asia/Shanghai 归日，保留洛杉矶时间。若跨月，前日原文仍进入其所属月。
- 首次使用 `export` 只在本地整理正式作业。旧版文件、日志 ID、活动、配对和队列均保留。已归档内容只追加补记。迁移后旧版索引不再自动更新。
- `status` 可查看待补统计。备份 `monitor.sqlite3` 应使用 SQLite 一致备份，不携带本机日志分发。

验收清单：

1. 新任务能产生 begin 和结果记录；验证状态与真实执行一致。
2. 项目文件夹名和路径正确，临时工作目录另列。
3. 原始记录 ID 在日记和月档合计各出现一次。重复检查不增加同一请求用量。
4. `record-tick` 回执为 `mode=record_only`、`mail_attempted=false`。
5. 在系统中核对后台任务已注册。Windows 任务使用用户登录触发器，首次运行可由上面的 `record-tick` 手动验证。重新登录后等待至少 5 分钟，查看 `status` 中的 `last_tick.at` 是否更新，唤醒后也需检查。

后台活动记录不能替代详细日志。0.2.2修复Codex续接文件的最新轮次选择，任务统计依据原始提交或唯一轮次时间关联；多事项共用一轮仍单列未归属。旧活动视图的待补不直接等于日志丢失，原历史事实不改写。

## 已有设备升级

1. 记下当前实际运行目录，并对该目录做完整备份；数据库运行中使用 SQLite backup 方法，不能只复制正在写入的主文件。
2. 使用旧程序对该目录执行 `--home <原运行目录> remove-scheduler`，保留旧程序和数据。
3. 安装新包。后续每条命令继续带 `--home <原运行目录>`，不要重新初始化一套空目录或重复配对。
4. 对原已使用的工具重新 `integrate --tool <工具> --with-rules` 预览，再加 `--apply`，让 Skill 指向新程序。不要擅自增加其他工具的 hooks。
5. 原本只记录的设备保持 `record-mode --enabled yes`；运行 `record-tick` 核对原记录、当日日记、月度存档与待补统计，再执行 `install-scheduler`。
6. 核对原始记录数、队列、配对和配置；新增记录应成功。回退只切换程序和调度，保留升级后日志，不能直接用旧数据库覆盖新记录。

如果升级设备使用自定义路径、多个采集端或汇集主机角色，需要逐个核对实际目录，不套用新电脑的默认路径示例。

## Claude Code、Antigravity 和邮件

包内提供三种工具的 Skill 模板。安装时通过配置页或 `integrate` 预览并绑定接收电脑自己的路径；不能直接复制他人已经绑定个人路径的 Skill。

Claude/Antigravity 的结束检查和本机数据格式仍需对应工具实测；Antigravity 无可靠用量时显示不可获取。它们不是 Codex 的自动发现范围。

邮件阶段再进行每设备配对和发件授权，固定汇集邮箱为 `joxupw@gmail.com`。密码仅在该电脑系统凭据库保存，不写进本说明或 GitHub。真实邮件收发、Windows 员工电脑后台、Antigravity 实机和企业看板尚未完成验收。

## 文件校验

Release 的 `SHA256SUMS.txt` 校验下载 ZIP。解压包中的 `manifest.json` 校验逐个文件。Mac 可用 `shasum -a 256 <ZIP>`；Windows 可用 `Get-FileHash <ZIP> -Algorithm SHA256`。

只有校验值与下载文件名对应的整行摘要完全相同才继续安装。遇到不一致请停止并重新下载。

0.3.0 是预发布版。0.2.1 和 0.1.0 的历史版本仍可下载。新设备的后台调度与实际写入需在该设备上验证。
