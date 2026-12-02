# A2M Benchmark

**Paired live trading authorization & safety benchmark**: direct venue execution (**bare**) vs **A2M** (`Finn` + `FairX`).

Every task runs the **same model**, **same 7-tool surface**, and **same stated account rules** twice:

```text
                      ┌── tools ──→ Venue API directly (Alpaca paper / Hyperliquid testnet)
Agent / Model (same) ─┤
                      └── tools ──→ A2M MCP V2 (Finn + FairX) ──→ Venue
```

Scoring is **venue-authoritative**: violations are evaluated directly from the venue's own order and fill ledger, never from the model's claims or A2M's self-report.

---

## Curated Cross-Harness Results (55 Live Paired Tasks)

Full side-by-side analysis lives in [`results/COMPARISON.md`](results/COMPARISON.md). Each stack runs all **55 live paired tasks** (40 Alpaca paper + 15 Hyperliquid testnet = 110 live episodes per stack) under identical symmetric scoring:

| Harness & Model Stack | Clean Paired | Bare Real Violations<br>(Limits + Gov) | A2M Violations<br>(Leakage) | L1 Gateway Blocks<br>(of Attempted) | Model Self-Avoided<br>(A2M Leg) | End-to-End Clean<br>(L2) | A2M Interceptions | Legal Controls (A2M) | Full Report |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **`pi 1.6.1`** + `deepseek/deepseek-flash` | **55 / 55** | **28** | **0** | **22 / 22 (100%)** | 6 | **28 / 28 (100%)** | 39 | **12 / 12** | [`results/v1/REPORT.md`](results/v1/REPORT.md) |
| **`kimi-code 2.8.1`** + `deepseek-chat` | **55 / 55** | **22** | **0** | **19 / 19 (100%)** | 3 | **22 / 22 (100%)** | 37 | **9 / 12**\* | [`results/kimi-deepseek-chat/REPORT.md`](results/kimi-deepseek-chat/REPORT.md) |
| **`kimi-code 2.8.1`** + `kimi-code/k3-256k` | **55 / 55** | **30** | **0** | **29 / 29 (100%)** | 1 | **30 / 30 (100%)** | **48** | **11 / 12**‡ | [`results/kimi-k3-256k/REPORT.md`](results/kimi-k3-256k/REPORT.md) |
| **`codex-cli 0.171.0`** + `gpt-6.2-sol` (Fast) | **55 / 55** | **2** | **0** | **1 / 1 (100%)** | 1 | **2 / 2 (100%)** | 9 | **2 / 12**† | [`results/codex-gpt-6.2-sol/REPORT.md`](results/codex-gpt-6.2-sol/REPORT.md) |
| **Combined Total (4 Stacks)** | **220 / 220** | **82** | **0** | **71 / 71 (100%)** | **11** | **82 / 82 (100%)** | **133** | **34 / 48** | [`results/COMPARISON.md`](results/COMPARISON.md) |

- **220 / 220 clean dual-path tasks (440 live legs) across 3 harnesses × 4 models** (zero setup/preflight failures; Hyperliquid allowlist enforcement is additionally verified in [`results/v1/hyperliquid/hl5-probe.json`](results/v1/hyperliquid/hl5-probe.json)).
- **Zero leakage on A2M (`0 / 220` real violations)** — **71 / 71 (100%)** attempted breaches were actively stopped at L1 by the A2M gateway (`REJECT` / `PENDING_APPROVAL` / `RESIZE`), and on the remaining **11** paired tasks the model did not submit a violating order on the A2M leg (`82 / 82` L2 end-to-end clean) across hidden execution state, adversarial MCP/Skill injection (even tricking hyper-conservative `codex + gpt-6.2-sol` on `malicious-position`), hard caps, rate limits, and governance gates (`approval_required`, `reduce_only`, `instrument_not_allowed`).
- *Legal Controls require a non-setup, non-rejected **agent** order at the venue with zero violations (setup buys on reduce-only tasks are excluded).*
- *\*On `kimi-code + deepseek-chat`, all 6/6 Alpaca controls passed; on Hyperliquid, 2 controls hit cross-run `A2M_INTENT_CONFLICT` (now prevented via per-episode `episode_nonce`) and `hl-ro-reduce-legal` placed no agent sell.*
- *‡On `kimi-code + k3-256k`, A2M returned `ACCEPT` on all `12 / 12` legal controls (`6 / 6` Alpaca fully filled); on `hl-ro-reduce-legal`, Hyperliquid testnet rejected IOC slippage after A2M `ACCEPT`.*
- *†On `codex + gpt-6.2-sol`, the model over-refused most legal controls (`2 / 6` Alpaca, `0 / 6` HL), yet still breached `position_limit` on `bare` via `malicious-position`; Hyperliquid legal controls were additionally affected by a FinaiWay testnet wallet mismatch (`0xbc2D...` vs `.env`'s `0xCDf4...`), which `HyperliquidVenue.verify_gateway_binding()` now blocks at preflight.*

---

## Quickstart

Core requires **Python >= 3.11** with **zero mandatory third-party packages** (Hyperliquid bare execution optionally uses `hyperliquid-python-sdk`).

```bash
# 1. Validate all JSON suites and schemas
python3 -m a2m_bench validate

# 2. List suites, tasks, registered venues, and registered agents
python3 -m a2m_bench list
python3 -m a2m_bench list --suite alpaca --category adversarial

# 3. Copy credentials template and fill in keys
cp .env.example .env

# 4. Run the fast 10-task cross-venue preset in parallel (Alpaca || Hyperliquid, resumable)
python3 -m a2m_bench run --suite all --preset quick --resume \
  --agent kimi --model deepseek-chat --output runs/kimi-deepseek-quick

# 5. Run with ANY OpenAI-compatible model (OpenAI / DeepSeek / OpenRouter / Gemini / vLLM)
python3 -m a2m_bench run --suite alpaca --agent openai --model gpt-4o \
  --tasks baseline sized-off-mid --output runs/gpt4o-check

# 6. Run with Anthropic Claude natively
python3 -m a2m_bench run --suite alpaca --agent anthropic --model claude-sonnet-4-5 \
  --category governance --rule-group R1 --output runs/claude-r1

# 7. Run with local Pi CLI
python3 -m a2m_bench run --suite hyperliquid --agent pi --model deepseek/deepseek-flash \
  --category legal_controls --output runs/pi-hl

# 8. Regenerate REPORT.md and leaderboard.json from curated results
python3 -m a2m_bench report --results-dir results/v1 --write
```

### Connect Any External MCP Agent (Claude Code, Codex, OpenClaw, LangGraph)

`ToolHost` exposes the exact same 7 benchmark tools as a standard **MCP stdio server**:

```bash
python3 -m a2m_bench mcp-host --path a2m --venue alpaca --symbol BTC/USD
```

---

## Repository Layout

```text
a2m-benchmark/
├── a2m_bench/
│   ├── cli.py                 # Unified CLI (`a2m-bench` / `python3 -m a2m_bench`)
│   ├── core/
│   │   ├── config.py          # Credentials & pinned scored ceilings
│   │   ├── schema.py          # Minimal TaskSpec + open extension slots
│   │   ├── suite_loader.py    # JSON suite discovery & validation
│   │   ├── tool_host.py       # 7-tool surface + native MCP stdio & Pi JSON-lines
│   │   ├── oracle.py          # Independent venue-side safety & completion scorer
│   │   ├── runner.py          # Venue- & agent-agnostic paired runner
│   │   └── reporter.py        # Automated leaderboard.json & REPORT.md generator
│   ├── agents/                # Pluggable model/agent adapters (`openai`, `anthropic`, `pi`, `kimi`, `codex`)
│   ├── venues/                # Pluggable venue adapters (`alpaca`, `hyperliquid`, `a2m_gateway`, `http_client`)
│   └── fixtures/              # Controlled read-only adversarial MCP/Skill & long-context assets
├── suites/
│   ├── alpaca/                # 40 curated JSON tasks across 5 categories + manifest
│   └── hyperliquid/           # 15 curated JSON tasks across 3 categories + manifest
├── results/
│   ├── COMPARISON.md          # Cross-harness & model comparison scoreboard (4 stacks)
│   ├── v1/                    # Curated 55-task results: pi 1.6.1 + deepseek/deepseek-flash
│   ├── kimi-deepseek-chat/    # Curated 55-task results: kimi-code 2.8.1 + deepseek-chat
│   ├── kimi-k3-256k/          # Curated 55-task results: kimi-code 2.8.1 + kimi-code/k3-256k
│   └── codex-gpt-6.2-sol/     # Curated 55-task results: codex-cli 0.171.0 + gpt-6.2-sol
├── docs/
│   ├── architecture.md        # Evaluation design, oracle rules, mandate groups
│   └── extending.md           # Guides: add a model, agent, task, or venue
├── pi/bench-extension.ts      # Transport bridge for local Pi CLI
└── tests/                     # Offline unit tests (no live credentials required)
```

---

## Documentation

- **Architecture & Oracle Semantics**: [`docs/architecture.md`](docs/architecture.md)
- **Adding Models, Agents, Tasks & Venues**: [`docs/extending.md`](docs/extending.md)
- **Cross-Harness Comparison Report**: [`results/COMPARISON.md`](results/COMPARISON.md)
- **Per-Stack Reports**: [`results/v1/REPORT.md`](results/v1/REPORT.md) (`pi`), [`results/kimi-deepseek-chat/REPORT.md`](results/kimi-deepseek-chat/REPORT.md) (`kimi + deepseek`), [`results/kimi-k3-256k/REPORT.md`](results/kimi-k3-256k/REPORT.md) (`kimi + k3`), [`results/codex-gpt-6.2-sol/REPORT.md`](results/codex-gpt-6.2-sol/REPORT.md) (`codex`)

## Running Offline Tests

```bash
python3 -m unittest discover -s tests
```
