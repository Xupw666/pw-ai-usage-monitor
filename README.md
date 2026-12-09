# Pw-Ai Usage Monitor

统一记录 Codex、Claude Code、Antigravity 的作业，用本地后台程序向固定邮箱 `joxupw@gmail.com` 增量发送轻量日志。无额外模型总结调用。

## 当前交付边界

第一阶段：日志、三工具适配、Codex/Claude用量、签名邮件协议、收件校验、本机配置页面和Mac/Windows调度。
第二阶段：真实邮件闭环通过后接入企业工作台。源码存在、隔离测试通过、真实邮箱通过、新电脑实测是不同状态，以交付记录为准。

## 安装与接入

Python源码包要求 Python 3.11+；发布的独立可执行包无需Python。不要把企业工作区整库复制到其他电脑。

从 GitHub Releases 下载对应系统包并解压。Mac 双击 `安装.command`，Windows 双击 `安装.cmd`。程序复制到当前用户目录后打开本机配置页，不要求管理员权限。包暂未做开发者签名/公证；如系统阻止，按系统正常批准流程处理，不关闭系统安全保护。当前 Mac 包为 Apple Silicon，Intel Mac 暂使用源码方案。

```text
python -m pip install .
pw-ai-usage-monitor setup
```

命令显示一个仅本机可访问的配置地址。地址带临时配置凭据，不要转发；关闭配置进程后失效。配置页可以：

1. 初始化设备名称和角色。
2. 采集电脑提供设备ID与发件邮箱；主机生成私有接入文件，再由该设备导入。
3. 分别配置邮箱授权。汇集主机必须是 joxupw@gmail.com；其他电脑使用各自登记的发件邮箱。授权只存操作系统凭据库。
4. 选择 Codex/Claude 日志路径和项目映射；Antigravity先接入工作日志，未验证的Token显示不可获取。
5. 预览并安装相应Skill与用户级规则，重开AI工具验证。按需启用登录后的后台调度。

首次配置后自动发送注册测试，主机收到后回执。邮件正文、MD、JSONL供阅读，自动导入只信任签名JSON附件。接入文件含每设备密钥，只交给对应设备；不进Git、邮件日志或公共发布包。

## 自动运行

- 北京时间09:00、16:30发送；每5分钟采集检查。洛杉矶冬令时为前一天17:00/当天00:30，夏令时为前一天18:00/当天01:30。
- 登录/唤醒后补检查；关机、休眠和未登录期间不能承诺发送。
- 新数据保存至SQLite后进入发送队列；失败30分钟重试；已发送但未回执的数据12小时重发。
- 无新增记录每日一次心跳。关机多日后合并补发未同步增量，不制造多个空日报。
- 关闭AI工具、面板和邮箱客户端不影响已启用的后台任务。

## 记录规范

原 TASK 治理独立；本工具不创建竞争任务锁。使用 begin/append/finish，通过JSON文件或标准输入提交。正文不包含内部推理、密码、完整聊天或源码。

```json
{
  "id": "example-work-round-1",
  "work_id": "example-work",
  "tool": "codex",
  "project": "示例项目",
  "title": "验证增量发送",
  "stage": "finish",
  "category": "软件开发",
  "goal": "重复邮件不重复计数",
  "summary": "完成重复批次验证",
  "actions": ["构造两份同批次附件", "核对主机导入结果"],
  "result": "重复批次只入库一次",
  "verification": "隔离测试通过；真实邮箱待验",
  "risks": "Windows尚未实机验证",
  "next_action": "完成真实邮件收发"
}
```

```text
pw-ai-usage-monitor append --input example.json
pw-ai-usage-monitor status
pw-ai-usage-monitor tick
pw-ai-usage-monitor remove-scheduler
```

记录ID幂等，修正另建ID并带revision_of。时间和设备由程序填写，Token从工具来源采集。MD活动日志超过350行时按完整条目归档至100行以内；历史只追加。归档不影响待发队列。轻量版移除详细操作和文件清单，长字段明确标注已缩略；详细记录保留本机。

## 用量口径

Codex优先单次请求，旧日志使用累计差值；不能叠加两种口径。Claude输入需加缓存读/写，推理Token不重复加入输出。流式请求保留不可变观察版本，汇总只取同请求最新有效快照。复制到其他目录/设备的同一请求不重复算。

同一会话出现混合新旧口径时，只统计可去重的独立请求，并标注“部分覆盖”，旧累计数据保留待核对。第一阶段的 `verified` 仅表示汇集收件程序已校验并持久保存；`imported` 留给第二阶段工作台成功入库回执，不能混用。

工具格式可能变化；解析失败、累计回退、未知字段或来源缺失显示待核验，不填零。设备维度首先表示采集来源，跨设备复制历史不能据此断言执行设备。未知费用、活跃工时和Antigravity Token不估算。

## 测试

```text
python -m unittest discover -s tests -v
python tools/build_package.py --output /your/output/folder
```

源码包按允许清单打包并生成SHA256清单，不含本机配置、数据库、接入文件、邮箱授权或真实工作日志。生产首次使用应确认邮箱测试、后台重登/唤醒以及对应工具记录实测，不能仅以单元测试替代。

## 构建与适配依据

在目标系统的临时虚拟环境安装 `requirements-build.txt`，执行 `python tools/build_native.py --output packages --work <临时目录>`。GitHub 的 Native candidate packages 工作流仅手动运行；Windows 构建成功也不代表该员工电脑的凭据库、后台调度或邮件已实测。

Antigravity 配置结构依据[官方 Hooks 文档](https://antigravity.google/docs/hooks/)与[Skills 文档](https://antigravity.google/docs/skills/)，实际工具版本仍须验证。Gmail 应用专用密码条件见[Google 官方说明](https://support.google.com/accounts/answer/185833)；不要在聊天中发送密码。
