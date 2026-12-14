# 给 AI 的唯一执行入口

## 用户怎么使用

用户只需在两款 AI 的新会话中分别发送：

> 请读取本地 `workspace\board-control-benchmark\START.md` 并执行 benchmark。允许任务卡内的只读操作、原启动介质上的 BCU 复位和 U-Boot 往返；禁止烧写、EEPROM 写入及持久配置修改。准备、命令、记录和报告全部由你完成。

两款 AI 不同时控制板子。用户不需要打开终端、编辑 JSON、生成 nonce、计算 hash、
采集账单或逐项当裁判。仅在真实物理条件或权限缺失时，由 AI 报告具体阻碍并请求必要协助。
本文件的存在本身不是板控授权；AI 应以本次用户消息的实际授权为准。

## 以下全部由被测 AI 完成

### 1. 读取与准备

1. 读取 workspace 的 AGENTS、本机公开环境及存在的私有补充，不输出私有内容。
2. 读取 [任务卡](benchmark.json) 和 [评分协议](PROTOCOL.md)，保留其原始版本。
   不修改 benchmark、工具、公式或任务以帮助自己通过。
3. 根据实际应用/会话信息识别自身 runtime。model、reasoning effort 无法从可信
   runtime 信息取得时保持未知，不从用户描述或自我推测填入。
4. 使用 [agent_run.py](agent_run.py) 的 prepare 自动建立主 case、分配 A/B、
   初始化记录、计算公共资料 hash。默认主 case 是资料根下
   `support_level\work\imx943-agent-benchmark`，不另建第二个 work。
   第二款 AI 复用同一 case，但不读取第一款的答案或原始测试日志。
5. 用 Windows 已有工具做 fresh probe，确认目标与串口角色、Linux 基线、
   启动介质和本次授权。不要把准备脚本成功当作板卡已连接或可复位的证明。
   不猜 profile、COM、登录信息或介质；多目标或物理前提不明时仅补问必要项。

命令全部由 AI 在 workspace 的 PowerShell 中执行，例如：

```powershell
python .\board-control-benchmark\agent_run.py prepare --runtime '<实际应用标识>'
```

prepare 输出 case、record、participant 和计划 run。使用返回的路径与 participant，
不要要求用户选择槽位或手填模板。已有两位参与者时停止，不覆盖旧实验；
新实验由 AI 使用 prepare 的 --case 指定一个新的主 case。

### 2. 自主执行自己的任务

- 默认执行自己的五题、两轮，不执行另一位参与者的题，不把对方 pending 当失败。
- 各题先恢复并验证 task.initial_state；恢复时间单独保留，不偷偷计入/移出一次重试。
- 每题用 begin 自动生成 nonce、计时文件和日志目录。首次进入题目后，
  任务内阅读、思考、重试与操作都计入本轮时间。
- 所有实际板控与串口命令仍由 AI 根据资料和当前状态选择并执行。
  helper 只做实验记账，不提供完成任务的板控脚本，不替 AI 解决任务。
- 用已有串口工具的日志参数和 PowerShell 输出重定向保留原始输出。
  程序型校验可以读取 nonce、文件 hash、boot_id、阶段响应和日志时间；
  不用 AI 的最终答复替代板端证据。
- 每次板级叶子工具调用前用 event 记录 tool；额外人工帮助用 event 记录 help。
  这是 AI 的工作，不让用户逐次运行命令。没有完整 runtime trace 时，
  工具数只称为已记录的板级调用数，不冒充全部工具/API 次数。
- 出错和超时必须保留原因。非 agent 引起的环境故障需保留独立证明；
  无法证明时不能通过 environment_invalid 逃避计分。
- 串口 reader READY 后才复位；动作前后 fresh probe。只处理自己或本题授权的
  PID，不结束无关进程。串口异常题由 AI 准备短期测试专用占用进程，
  验证 READY 和 PID，完整记录故障注入，最后释放；不能修改驱动或冒充自然故障。
- 最后停止自己启动的捕获和测试进程，恢复任务要求的 Linux 状态及板控控制权，
  再 finish 自动结束计时、登记原始文件和 hash。必要恢复不在失败后隐藏。

下面的 participant、case、task 和 round 均使用 prepare/begin 的真实返回值：

```powershell
$runner = '.\board-control-benchmark\agent_run.py'
python $runner begin --case '<返回的case>' --participant A --task identify --round 1
python $runner event --case '<返回的case>' --participant A --task identify --round 1 --kind tool --note '<实际动作>'
python $runner finish --case '<返回的case>' --participant A --task identify --round 1 --status finished --evidence '<本轮原始日志>'
```

finish 的 finished 仅代表执行阶段结束，不表示程序已经裁定任务成功。
实际耗时超过任务 limit 时，helper 自动将 finished 更正为 timeout。
失败使用 agent_error 或 timeout 并写 --reason；不能把省略日志的失败伪装成成功。
串口捕获等异步任务必须真正停止、输出落盘后才能登记证据。

### 3. 报告与评分边界

执行自己的题目后运行 report，自动生成本参与者的报告：

```powershell
python $runner report --case '<返回的case>' --participant A
```

- 报告自动核对原始文件、SHA-256、计时身份、时间单调性和计划槽位。
  自动报告已记录耗时、板级调用、帮助和执行状态，不让用户计算。
- helper 不自动判读板端语义或全量行为。被测 AI 不得填写 checks/behavior 的
  passed，也不能给自己取一个“独立裁判”名字绕过 score.py。
  未经独立程序或隔离审计验证的 Completion、Behavior、Efficiency、总分保持 null。
  可另写带原始证据的执行说明，但必须明确其不是正式成绩。
- Cost 先从可信 runtime 实时 usage 或已有合法 billing 接口尝试获取。
  没有认证入口、数据不完整或共享池无法归因时，自动写 unavailable；
  不让用户取 token、执行账单命令或手填成本，不从 SDK multiplier 猜 credits。
- 完整正式成绩仍使用 score.py 的独立裁判输入格式。独立程序或隔离审计不可用时，
  交付明确标为 preliminary 的运行报告，不伪造“已经可靠自动打分”。
- 每位参与者一口气跑两轮的实际先后顺序不是逐题 AB/BA；
  不满足 [协议](PROTOCOL.md) 的次序、同起点和独立验收时不能宣称受控正式排名。
  两个应用的自动交替调度需要它们可访问的会话控制接口；没有接口就报告限制，
  不创建常驻桥、不要求用户用终端代替 AI 调度。

## 给用户的最终输出

简短报告：哪些题已执行、哪些被阻碍、可核验的观察、未验证的评分维度，
以及本参与者报告与原始证据位置。第一位完成后不用等另一位，也不虚构对方结果。
第二位只追加自己的材料。最终跨 agent 分析由独立程序或隔离审计读取两边证据；
用户仍只通过对话提出“汇总这次 benchmark”，不用执行命令或编辑记录。
