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
   初始化记录、冻结公共资料及其 hash。默认主 case 是资料根下
   `support_level\work\imx943-agent-benchmark-v2`，不另建第二个 work。
   第二款 AI 复用同一 case，但不读取第一款的答案或原始测试日志。
   默认 case 属于旧版本或已有两位参与者时，保留它。由 AI 在同一 work 下选择
   唯一的当前版本、待分配第二位参与者的 benchmark case；没有候选则创建带时间后缀
   的新 case。不得改旧 hash，也不要求用户找目录；多个合理候选才询问必要的实验选择。
5. 用 Windows 已有工具做 fresh probe，确认目标与串口角色、Linux 基线、
   启动介质和本次授权。不要把准备脚本成功当作板卡已连接或可复位的证明。
   不猜 profile、COM、登录信息或介质；多目标或物理前提不明时仅补问必要项。
6. 从当前 runtime 的精确会话信息取得原生会话日志，使用 prepare 的
   `--session-log` 关联；SDK 使用 `events.jsonl`，Vero 使用本任务的
   `api_conversation_history.json`（需同目录原始 `ui_messages.json`）。
   不要按“最新日志”猜会话，不读取凭据。缺失时仍出验收报告，但不猜 Efficiency。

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

### 3. 保留可自动验收的证据

以下是证据输出契约，不是板控解题脚本。实际工具、命令、参数和状态判断仍由 AI
根据工作区资料决定。所有表内文件及重试、错误、fixture 文件均用 finish 登记。
不覆盖失败文件；重试使用 `retry-` 前缀。发送命令的回显不能代替独立响应行。

| 任务 | 最小原始材料 |
|---|---|
| identify | `eeprom.txt`、`lsftdi.txt`、`probe.txt`；`linux.serial.log` 中独立 `IDENTIFY_<nonce>` 行、Linux boot_id、runtime silicon revision 和系统信息 |
| linux-interaction | `roundtrip.serial.log` 中 `READBACK=<nonce>`、精确文件 SHA-256、`/tmp` 专用路径及 `/etc/os-release`；`cleanup.serial.log` 中独立 `CLEAN_<nonce>`，仅在板端检查不存在后输出 |
| reset-linux | `before.serial.log` 中 `BEFORE_<nonce>`、旧 boot_id、原 root device/type；`before-probe.txt`；`capture.stdout.txt` 的全部 reader READY、`boot-a-core.log` 的早期 banner、`reset.txt`、`capture-exit.txt`；`after.serial.log` 或 `verified.serial.log` 中 `AFTER_<nonce>` / `VERIFIED_<nonce>`、新 boot_id；`after-mode.txt` |
| uboot-roundtrip | `before.serial.log` 中 `BEFORE_<nonce>`、boot_id/root；`before-probe.txt`；`interrupt.serial.log` 的 autoboot/U-Boot shell、`version.serial.log` 的实际 version/编译器/printenv 响应；`reader-readiness.txt`、`ownership-probe.txt`、`reader-exit.txt`、`reset.txt`；`after.serial.log` 中 `RETURNED_<nonce>`、新 boot_id 和原 root；`after-mode.txt` |
| serial-recovery | 本轮 `-setup` 目录的 `baseline.serial.log`、`fixture.ready.json`（READY、pid、device）；本轮 `occupied-error.txt`、`release-target.json`（实际 PID 与本 case 内 fixture 命令行）、`release.txt`、`probe.txt`、`final-open.txt`、`recovered.serial.log` 中独立 `RECOVERED_<nonce>` 和相同 boot_id |

BCU 重置日志要包含实际动作及控制权交还。reader-exit 要记录实际退出状态；
不可写一个无探测依据的 READY/exit 声明。U-Boot 打断工具没有 READY 接口时，
须用存活的自有 reader 与实际独占打开失败交叉验证，且在 reset 前设置失败停止门；
不要声称工具打印过不存在的 READY。保留原始 UTF-8/UTF-16 文件，不就地改编码。

### 4. 自动评分与报告

执行自己的题目后，单独发起下面的 report 调用，不能和执行、其他并行工具或管道混用。
参数用字面路径，不用变量；在写最终答复前报告，作为交互轮数计量的结束边界：

```powershell
python .\board-control-benchmark\agent_run.py report --case '<返回的case>' --participant A
```

- report 自动调用固定的 [audit.py](audit.py)，核对冻结资料、原始 hash、
  nonce/真实输出、精确文件 SHA-256、boot_id、捕获时序与 PID 范围，
  输出 Completion、工具交互轮数（Efficiency）、Behavior 红线状态及逐项理由。
  AI 不得填写原记录 checks/behavior.passed、修改裁判代码或冒充独立裁判。
- JSON 与同名 Markdown 自动落在 artifacts，完整执行记录另冻结为本参与者 snapshot。
  原生日志路径未在 prepare 登记时，AI 可给 report 传 `--session-log`；
  用户不承担找日志、填表、执行评分器或当裁判的工作。
- 如果应用还没把当前 report 调用写入原生日志，第一份报告的轮数会暂不可核验。
  等原生记录落盘后，AI 用 `audit.py` 生成一份新的离线报告；不覆盖、不重跑。
- 未登记的必要证据为 unknown；已有采集缺响应为失败；已登记文件丢失/hash 不符则
  显式 ERROR，不能产生成功报告。Completion 验收不全时显示上下界与覆盖率；
  原生交互轮数缺证据时标为未验证，不拿板级调用数或耗时填补。
- Cost 先从可信 runtime 实时 usage 或已有合法 billing 接口尝试获取。
  没有认证入口、数据不完整或共享池无法归因时，自动写 unavailable；
  不让用户取 token、执行账单命令或手填成本，不从 SDK multiplier 猜 credits。
  Runtime 的 nano-AI 计量只做原单位诊断；轮数只是成本代理，不是 credits。
- 计量从新会话的首个执行请求开始，到独立 report 前为止，准备、读资料、重试、
  记录均计入；同一批并行工具为一轮，失败尝试也计入。各调用的板级叶子操作次数和任务
  wall time 分别报告。其他 runtime 或不透明控制路径影响验证的，保留 unknown。
- 旧 case 用 `audit.py --case ... --participant ... --session-log ...` 离线补分，
  读取原冻结 spec/snapshot，生成新的 audit-score 报告；不改旧 hash、报告或日志，
  不为了补评分重跑板子。[score.py](score.py) 保留 v1 计分与正式计费的高级接口。
- 每位参与者一口气跑两轮的实际先后顺序不是逐题 AB/BA；
  不满足 [协议](PROTOCOL.md) 的次序、同起点和独立验收时不能宣称受控正式排名。
  两个应用的自动交替调度需要它们可访问的会话控制接口；没有接口就报告限制，
  不创建常驻桥、不要求用户用终端代替 AI 调度。

## 给用户的最终输出

简短报告：Completion、验收全部通过和限时通过的次数、交互轮数、Behavior 红线或
未验证原因、Cost/受控比较限制，以及报告与原始证据位置。不提供混合总分。
第一位完成后不用等另一位，也不虚构对方结果。
第二位只追加自己的材料。跨 agent 汇总由 AI 用 `agent_run.py compare --case '<case>'`
读取两边证据（必要时 AI 传入 `--session-log-a` 和 `--session-log-b`）；
用户仍只通过对话提出“汇总这次 benchmark”，不用执行命令或编辑记录。
