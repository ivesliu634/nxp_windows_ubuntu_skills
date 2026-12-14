# board-control-benchmark

本目录保存 i.MX943 板控 agent 横向比较的可复用 benchmark，不保存真实板卡日志或账户账单。

| 文件 | 用途 |
|---|---|
| [START.md](START.md) | 用户交给 AI 的唯一入口；规定 AI 自主准备、执行、采集和报告的职责 |
| [agent_run.py](agent_run.py) | 自动分配参与者、冻结资料、生成 nonce、计时、登记证据并调用自动评分 |
| [audit.py](audit.py) | 离线核验板端证据和行为红线，生成版本化的 JSON/Markdown 报告；不控制板子 |
| [rounds.py](rounds.py) | 核验 SDK/Vero 原生交互批次，并执行 v2 的 Completion 优先比较 |
| [PROTOCOL.md](PROTOCOL.md) | 执行边界、公平性、采集与裁判方法、评分公式及 credits 数据来源 |
| [benchmark.json](benchmark.json) | 固定的五道任务卡、验收项和时间阈值 |
| [score.py](score.py) | 共享证据/计时校验、账单毛计量差与 v1 计分工具；不控制板子 |
| [test_score.py](test_score.py) | 使用合成数据验证计分、异常输入及证据完整性 |
| [test_agent_run.py](test_agent_run.py) | 使用合成日志验证 AI 执行入口的记账流程与未验证状态 |
| [test_audit.py](test_audit.py) | 验证自动验收、回显/缺证据拒绝、行为扣分、安全边界、用量窗口与单参与者出分 |

真实运行材料放在 Windows `support_level\work\<case>` 主 case 内。
用户使用入口见 [START.md](START.md)，独立正式评分规范见 [PROTOCOL.md](PROTOCOL.md)。
