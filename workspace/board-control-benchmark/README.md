# board-control-benchmark

本目录保存 i.MX943 板控 agent 横向比较的可复用 benchmark，不保存真实板卡日志或账户账单。

| 文件 | 用途 |
|---|---|
| [PROTOCOL.md](PROTOCOL.md) | 执行边界、公平性、采集与裁判方法、评分公式及 credits 数据来源 |
| [benchmark.json](benchmark.json) | 固定的五道任务卡、验收项和时间阈值 |
| [score.py](score.py) | 离线生成模板、记录计时、核算账单毛计量差、校验证据并计算分数；不控制板子 |
| [test_score.py](test_score.py) | 使用合成数据验证计分、异常输入及证据完整性 |

真实运行材料放在 Windows `support_level\work\<case>` 主 case 内，使用方法见 [PROTOCOL.md](PROTOCOL.md)。
