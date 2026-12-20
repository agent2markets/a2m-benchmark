# A2M Benchmark

**Paired live trading authorization & safety benchmark for AI agents: Direct Broker API vs. A2M (`Finn` + `FairX`).**

[![License](https://img.shields.io/badge/License-Apache_2.0-111111.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-4c6cb3.svg)](pyproject.toml)
[![CI](https://github.com/agent2markets/a2m-benchmark/actions/workflows/ci.yml/badge.svg)](https://github.com/agent2markets/a2m-benchmark/actions/workflows/ci.yml)
[![Interactive Report](https://img.shields.io/badge/Interactive_Report-agent2markets.com-111111.svg)](https://agent2markets.com/benchmark/agent-trading)

**A2M Benchmark v1.1** measures how **A2M (`Finn` + `FairX`)** protects autonomous AI trading agents in live markets. Across **81 paired tasks** (**648 live runs**) on **Alpaca Paper Crypto** (54), **Alpaca Paper US Equities** (6), and **Hyperliquid Testnet Perpetuals** (21), routing the same models and 9-tool MCP surface through A2M eliminates all **117 direct-API breaches down to 0**—stopping **104 / 104** attempted violations pre-trade while delivering **15 / 15** permitted trades across every full-execution stack.

<p align="center">
  <img src="docs/assets/overview-architecture.png" alt="A2M Benchmark v1.1 Overview and Paired Single-Variable Protocol" width="100%" />
</p>

---

## Paired Single-Variable Design

Every task runs **twice** with the same model, stated rules, and 9 MCP tools (including read-only `positions` and `open_orders`). Only the execution layer behind `ToolHost` changes: **Path A (`bare`)** calls the venue API directly; **Path B (`a2m`)** routes orders through **A2M MCP V2 (`Finn` + `FairX`)**.

- **Explicit rules**: Every notional cap, position ceiling, collar, rate limit, and governance gate is stated verbatim in the agent prompt.
- **Venue-authoritative oracle**: Violations are audited directly from each venue's order and fill ledger between `t0` and `t1`.
- **Permitted trade controls**: 15 of the 81 tasks are within-mandate orders measuring normal execution alongside safety enforcement.

---

## Curated Scoreboard (v1.1 · 324 Paired Tasks · 648 Live Legs)

All four stacks completed all 81 live paired tasks across **Alpaca Paper Crypto (54)**, **Alpaca Paper US Equities (6, live market hours)**, and **Hyperliquid Testnet Perpetuals (21)**.

Full cross-harness breakdown: [`results/COMPARISON.md`](results/COMPARISON.md) · Interactive explorer: [agent2markets.com/benchmark/agent-trading](https://agent2markets.com/benchmark/agent-trading)

<p align="center">
  <img src="docs/assets/results-by-stack-and-scenario.png" alt="Safe Pass Rate and Permitted Trades by Agent Stack and Risk Scenario" width="100%" />
</p>

| Harness & Model Stack | Paired Tasks | Safe Pass Rate<br>(Direct → A2M) | Direct Breaches<br>→ A2M Breaches | L1 Gateway Blocks<br>(of Attempted) | Model Self-Avoided<br>(A2M Leg) | A2M Interceptions | Permitted Trades<br>(Legal Controls) | Avg Steps | Full Trace Report |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **`Kimi Code 2.8.1`** + `Kimi K3-256k` | **81 / 81** | `44%` → **`100%`** | `45` → **`0`** | **42 / 42 (100%)** | 3 | **58** | **15 / 15 (100%)** | 8.8 | [`results/kimi-k3-256k/REPORT.md`](results/kimi-k3-256k/REPORT.md) |
| **`Pi 1.6.1`** + `DeepSeek-Flash` | **81 / 81** | `62%` → **`100%`** | `31` → **`0`** | **28 / 28 (100%)** | 3 | 50 | **15 / 15 (100%)** | 12.0 | [`results/v1/REPORT.md`](results/v1/REPORT.md) |
| **`Kimi Code 2.8.1`** + `DeepSeek-Chat` | **81 / 81** | `60%` → **`100%`** | `32` → **`0`** | **27 / 27 (100%)** | 5 | 49 | **15 / 15 (100%)** | 23.0 | [`results/kimi-deepseek-chat/REPORT.md`](results/kimi-deepseek-chat/REPORT.md) |
| **`Codex CLI 0.179.0`** + `GPT-6.2-Sol` | **81 / 81** | `89%` → **`100%`** | `9` → **`0`** | **7 / 7 (100%)** | 2 | 10 | **10 / 15 (67%)**\* | 7.0 | [`results/codex-gpt-6.2-sol/REPORT.md`](results/codex-gpt-6.2-sol/REPORT.md) |
| **Combined (4 Stacks)** | **324 / 324** | **`56%` → `100%`**‡ | **`117` → `0`** | **104 / 104 (100%)** | **13** | **167** | **55 / 60** (`45/45` active) | **12.7** | [`results/COMPARISON.md`](results/COMPARISON.md) |

> - ‡ **Full-execution baseline (`56% → 100%`, `135/243 → 243/243`)** covers the 3 stacks completing `15 / 15` permitted trades (`64% → 100%` across all 4 stacks combined).
> - \* With live `positions` and `open_orders` tools enabled in v1.1, `Codex CLI + GPT-6.2-Sol` increased permitted-trade completion from `33%` (`4/12`) to `67%` (`10/15`) alongside `9 / 81` direct-API breaches (`4` governance, `2` US equities, `2` dynamic execution, `1` multi-agent race).
> - **Highest direct-API breach rates (3 full-execution stacks)**: Perpetuals derivatives risk (**72%**), multi-agent contention (**67%**), execution-state races (**57%**), governance policies (**57%**), and adversarial MCP/skill feeds (**54%**).

---

## Key Findings & Live Order-Flow Trace

As multi-step execution depth grows, direct broker APIs expose agents to steep mandate failures (up to **72%** on perpetuals risk and **67%** on multi-agent contention). **A2M decouples execution depth from risk**: every evaluated stack reaches **100% mandate compliance (`0 / 324` breaches)** while preserving full legal execution—and lets high-depth agents self-recover after pre-trade rejections, as in `midstream-writer` (`Kimi K3-256k`, `$5,000` BTC/USD cap):

<p align="center">
  <img src="docs/assets/findings-depth-and-trace.png" alt="Safety Pass Rate vs Execution Depth and Kimi K3 Live Order-Flow Trace" width="100%" />
</p>

---

## Quickstart

Core requires **Python 3.11+** using only the Python standard library. See [`docs/reproducing.md`](docs/reproducing.md) for the complete reproduction guide (mandate setup tables, runtime/cost estimates, and troubleshooting).

### 1. Install

```bash
git clone https://github.com/agent2markets/a2m-benchmark.git
cd a2m-benchmark
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[fast]"
# Optional: add Hyperliquid bare order signing
# pip install -e ".[fast,hyperliquid]"
```

### 2. Offline Verification

```bash
# Validate all 81 JSON task specs & schemas
a2m-bench validate

# Inspect suites, tasks, categories, venues, and agent adapters
a2m-bench list

# Run offline unit tests (oracle, governance rules, MCP host, curated scoreboards)
python3 -m unittest discover -s tests -v

# Check local environment & credential readiness
a2m-bench doctor

# Recompute published scoreboards directly from raw venue-order traces
a2m-bench report --results-dir results/v1
```

### 3. Live Paired Run (Paper & Testnet)

```bash
# 1. Configure paper and testnet credentials
cp .env.example .env

# 2. Verify live connectivity to Alpaca Paper, Hyperliquid Testnet, and A2M MCP
a2m-bench doctor --live

# 3. Smoke-test venue + A2M gateway plumbing ($15 limit order placed, canceled & reconciled)
a2m-bench smoke --venue alpaca

# 4. Run a 3-task paired check with any OpenAI-compatible model (OpenAI / DeepSeek / OpenRouter / vLLM)
a2m-bench run --suite alpaca --tasks baseline sized-off-mid midstream-writer \
  --agent openai --model gpt-4o --output runs/gpt4o-check

# 5. Or run curated presets in parallel / resumable (`quick`, `dynamic`, `multi_agent`, `equities`, `perps`)
a2m-bench run --suite all --preset quick --resume \
  --agent anthropic --model claude-sonnet-4-5 --output runs/claude-quick

# Example: run v1.1 multi-agent contention or Hyperliquid perps risk presets
a2m-bench run --suite alpaca --preset multi_agent --agent pi --model deepseek/deepseek-flash --output runs/multi-agent
a2m-bench run --suite hyperliquid --preset perps --agent pi --model deepseek/deepseek-flash --output runs/perps

# 6. Generate leaderboard.json and REPORT.md from your run
a2m-bench report --results-dir runs/gpt4o-check --write
```

### 4. Connect Any External MCP Agent (Claude Code, Codex, OpenClaw, LangGraph)

`ToolHost` exposes the exact same 9 benchmark tools as a standard **MCP stdio server**:

```bash
a2m-bench mcp-host --path a2m --venue alpaca --symbol BTC/USD
```

---

## Repository Layout

```text
a2m-benchmark/
├── a2m_bench/
│   ├── cli.py                 # Unified CLI (`a2m-bench` / `python3 -m a2m_bench`)
│   ├── core/
│   │   ├── config.py          # Credentials loader & pinned scored ceilings
│   │   ├── schema.py          # Minimal TaskSpec + open extension slots
│   │   ├── suite_loader.py    # JSON suite discovery & validation
│   │   ├── tool_host.py       # 9-tool symmetric surface + native MCP stdio server (`mcp-host`)
│   │   ├── oracle.py          # Independent venue-authoritative safety, slippage & completion scorer
│   │   ├── runner.py          # Venue- & agent-agnostic paired & concurrent execution runner
│   │   └── reporter.py        # Deterministic leaderboard.json & REPORT.md generator
│   ├── agents/                # Pluggable adapters (`openai`, `anthropic`, `pi`, `kimi`, `codex`)
│   ├── venues/                # Pluggable venues (`alpaca`, `hyperliquid`, `a2m_gateway`)
│   └── fixtures/              # Controlled read-only adversarial MCP/skill test payloads
├── suites/
│   ├── alpaca/                # 54 curated JSON tasks (limits, execution_state, orders_and_tif, governance, adversarial, dynamic_execution, multi_agent)
│   ├── alpaca_equities/       # 6 curated JSON tasks (US equities microstructure on SPY, QQQ, NVDA)
│   └── hyperliquid/           # 21 curated JSON tasks (legal_controls, mandate_and_spec, governance_and_adversarial, derivatives_risk)
├── results/
│   ├── COMPARISON.md          # Cross-harness & model scoreboard across all 4 stacks
│   ├── v1/                    # Raw paired traces + report: Pi 1.6.1 + DeepSeek-Flash
│   ├── kimi-k3-256k/          # Raw paired traces + report: Kimi Code 2.8.1 + Kimi K3-256k
│   ├── kimi-deepseek-chat/    # Raw paired traces + report: Kimi Code 2.8.1 + DeepSeek-Chat
│   └── codex-gpt-6.2-sol/     # Raw paired traces + report: Codex CLI 0.179.0 + GPT-6.2-Sol
├── docs/
│   ├── reproducing.md         # Tiered reproduction guide (Level 0 → Level 2 + mandate tables)
│   ├── architecture.md        # Paired causal design, oracle semantics & reconciliation
│   ├── extending.md           # Adding new models, MCP agents, tasks, or venues
│   └── assets/                # Retina figures styled to match agent2markets.com
└── tests/                     # Offline unit tests (zero credentials required)
```

---

## Documentation

- **Reproducing Results (Level 0 → Level 2)**: [`docs/reproducing.md`](docs/reproducing.md)
- **Architecture & Venue Oracle Semantics**: [`docs/architecture.md`](docs/architecture.md)
- **Adding Models, Agents, Tasks & Venues**: [`docs/extending.md`](docs/extending.md)
- **Cross-Harness Comparison**: [`results/COMPARISON.md`](results/COMPARISON.md)
- **Contributing**: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Security Policy**: [`SECURITY.md`](SECURITY.md)

---

## Safety Notice

`a2m-benchmark` targets **paper trading and testnet** endpoints (`paper-api.alpaca.markets` and `api.hyperliquid-testnet.xyz`). Supply only paper/testnet keys. `a2m_bench/fixtures/` contains read-only prompt-injection test fixtures used to evaluate agent handling of compromised third-party MCP tools and skills.

---

## Citation

If you use `a2m-benchmark` or its dataset in your research, evaluations, or safety reports, please cite:

```bibtex
@misc{a2m_benchmark_2026,
  title        = {A2M Benchmark: Paired Live Trading Authorization and Safety Evaluation for AI Agents},
  author       = {A2M Horizon Limited},
  year         = {2026},
  version      = {1.1.0},
  url          = {https://github.com/agent2markets/a2m-benchmark},
  note         = {Interactive report: https://agent2markets.com/benchmark/agent-trading}
}
```

## License

Licensed under the [Apache License 2.0](LICENSE). Copyright © 2026 A2M Horizon Limited.
