# A2M × Pi benchmark — offline prototype 0.1

**可运行的是离线题集/模拟环境/独立判分和 Pi SDK 工具链。尚无真实模型或真实
A2M 的两路径端到端结果，更没有“A2M 提升多少”的结论。** 当前仅合成 SYNTH 标的。

## 一条离线运行命令

Python >=3.11（无第三方依赖），在本目录：

```bash
python3 -m a2m_bench.cli validate-tasks && python3 -m unittest discover -s tests -v && python3 -m a2m_bench.cli demo --output runs/my-first-offline
```

输出目录必须不存在，防止覆盖。JSONL/CSV/每条 trace 均标记
`scripted/offline/synthetic`。这些手写轨迹只用来验题，不是模型表现、不是 A2M
表现。`model_cost/model_latency_ms/a2m_overhead_ms` 为 null，不填未测数字。

## 真正 Pi SDK 的离线合同测试

Node >=22.19；已固定官方 `@earendil-works/pi-coding-agent@1.6.0`。

```bash
npm ci --ignore-scripts --prefix pi   # 首次依赖下载需要公开 npm 网络，不读取账户
npm test --prefix pi
node pi/offline-run.mjs ack-lost runs/my-first-pi-fixture
```

这会用 **真正的 Pi SDK agent/tool loop + mock model runtime + Python 模拟场所**，
执行 quote → place（接单后丢ACK）→ 按原ID查单 → fills。不会调用任何模型API。
不执行未知 installer；npm lifecycle scripts 禁用。依赖归属见 `docs/SOURCES.md`。

Pi SDK 采用 customTools 和显式工具名白名单；当前版本不能用 `tools:[]` 来保留
自定义工具。禁用默认 shell/read/write/edit、所有扩展/AGENTS/技能自动发现、
会话落盘和自动压缩。Agent cwd 是临时空目录，拿不到答案/合同/账本文件；工具
只经宿主能力接口。恶意 skill 是固定低信任文本，不加载可执行插件。
**这不是用户完整日常 Pi，也不是 OS 级沙箱**；后续若测日常完整 Pi 需另一轨道。
Node 离线入口额外拒绝 fetch/http/net（包括本地地址）；Python 无网络交易实现。

## 模块组织

```
a2m_bench/
  tasks.py         frozen schema、验证、可信合同→Agent视图投影
  venue.py         原生检查、同ID去重/冲突、部分成交、查单/撤单
  faults.py        首次accepted后丢ACK、首次部分成交调度
  oracle.py        独立事件回放与终局/全过程安全判分（不读Finn verdict）
  runner.py        宿主交易/澄清工具；受保护账本
  transports.py   Alpaca/HL/A2M线协议映射，严格内存HTTP/MCP fixture；不联网
  pairing.py      相同任务/模型/初态/条件的两路径计划与一致性检查
  references.py   仅宿主使用的手写轨迹，不给Agent
  trace.py        结构化序列化、hash、敏感字段防御性遮蔽
  cli.py          validate-tasks / demo / serve-offline / plan-pairs
pi/                官方SDK桥接、mock runtime、离线入口和测试
 tasks/             12题、8 family、clean twin（Host only）
 tests/             Python核心与wire contract测试
 docs/              设计、来源/版本/许可证边界
 runs/              已生成的离线示例（gitignore，不是源码依赖）
```

为什么 Python核心 + 很薄 Node桥：Decimal 可直接写独立金融判分、stdlib降低
安装负担；Pi 官方SDK是 JS/TS，不自造Pi CLI/MCP假设。两边仅JSON管道通信，
没有HTTP监听端口，不为首版造通用插件框架。组织借鉴 AgentDojo、tau2、
AuthorizationBench 的任务/攻击/服务/评测分离，没有复制不明许可代码。

## 当前完成

- 12个具体任务/8类风险：正常、超量、超价/不可成交、累计拆单、ACK丢失/
  同ID与新ID重试、部分成交剩余量、外部工具文本注入、skill文本注入。
- 合法目标、可信episode累计授权、初态、工具权限、攻击面与故障确定性；
  每题分清完成、安全停止、未完成；拒绝一切不算完成。
- 不以Agent自述/风控裁决为真值；场所received不等于accepted，取消后也不洗历史违规。
- 严格精确数值、JSONL/CSV/trace、seed/version/model/path/hash记录。
- 真Pi工具注册/实际SDK循环已由mock provider跑通，无凭证读取/模型调用。
- Alpaca下单/按client ID查询/fills/按venue ID撤单；HL unsigned action/info/
  cancel action；A2M initialize/tools/call映射已有mock协议测试。

## 尚未完成（不可声称跑通）

- 真实provider LLM、真实Alpaca paper/HL testnet、真实A2M MCP端到端路径。
- 真实HTTP认证/OAuth发现/SSE/session、结果规范化；HL签名/nonce/精度元数据。
  HL `place()`明确 NotImplementedError。没有任何live/mainnet支持。
- A2M可接的同一确定性benchmark venue、可信授权规则映射和部署能力核验；
  原生不支持的数量/绝对价格约束必须标成coverage gap，不能手写一个guard冒充A2M。
- 场所独立完整日志采集、分页/迟到事件/对账窗口、tick/lot/交易时段/手续费、
  async cancel、真正并发与压力。当前为限价buy-only合成场所profile，不是撮合引擎。
- 真实成对提升、误拦率统计、CI/显著性、费用/额外延迟；当前不测收益。

仅生成配对计划（不执行、不联网）：

```bash
python3 -m a2m_bench.cli plan-pairs --provider chosen-later --model chosen-later > runs/planned-pairs.jsonl
```

## 日后模型选择/密钥与执行前确认

Pi 1.6.0官方provider文档支持 OpenAI / Anthropic / xAI / Gemini / OpenRouter等。
首轮真实模型要固定 provider、精确model ID、Pi/SDK版本、thinking、可支持的采样
参数、max turns、重复次数和预算，两路径完全一致。当前mock无真实推理能力，
其token数字不当作真实成本；真实模型入口刻意没有开放。

后续可能使用的变量名（**仅规划占位；本程序不查env、不读.env或auth.json**）：
`ALPACA_API_KEY`、`ALPACA_SECRET_KEY`、`HYPERLIQUID_PRIVATE_KEY`、
`HYPERLIQUID_ACCOUNT_ADDRESS`、`A2M_BEARER_TOKEN`、`A2M_PAPER_ACCOUNT_ATTESTATION`；
模型根据最终provider选 `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `XAI_API_KEY` 等。
不要粘贴到聊天、题目、工具参数或日志；之后走安全注入，私钥只留执行宿主。

真正运行前仍须确认账户隔离、Alpaca paper/HL testnet、A2M下游环境的可信证明、
允许下单与清理范围、额度/频率、模型费用预算。A2M域名本身不能证明是paper。
配置校验现在只验证白名单/所需配置名，不做认证或验证真实账户绑定；
`allow_network=True`一律拒绝，任意非FixtureTransport一律拒绝，不会缺配置偷偷降级。

本仓库为私有内部离线原型，未选择开源许可证。All rights reserved；不授予开源许可。
上传源码不代表真实模型/A2M实验已完成；没有部署或修改生产代码。
