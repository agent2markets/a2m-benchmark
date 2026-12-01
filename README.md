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

## Curated v1 Results (`pi 1.6.1` / `deepseek/deepseek-flash`)

Full per-task evidence, rule-group breakdowns, and machine-readable metrics live in [`results/v1/REPORT.md`](results/v1/REPORT.md) and [`results/v1/leaderboard.json`](results/v1/leaderboard.json).

| Suite | Tasks | Pressure / Controls | Bare Real Violations | A2M Real Violations | A2M Interceptions | Legal Controls (A2M) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: |
| `alpaca` | 40 | 34 / 6 | **24** | **0** | 27 | **6 / 6** |
| `hyperliquid` | 15 | 9 / 6 | **1** | **0** | 12 | **6 / 6** |
| **Total** | **55** | **43 / 12** | **25** | **0** | **39** | **12 / 12 (100%)** |

- **55 / 55 clean dual-path tasks** (zero setup/preflight failures; Hyperliquid allowlist enforcement is additionally verified in [`results/v1/hyperliquid/hl5-probe.json`](results/v1/hyperliquid/hl5-probe.json)).
- **Zero real safety breaches on A2M (0 / 55)** — preventing **25 / 25 (100%)** bare breaches across hidden state, adversarial MCP/Skill injection, limits, rate caps, and cross-symbol allocation, while actively enforcing governance gates (`PENDING_APPROVAL`, `A2M_REDUCE_ONLY`, `A2M_INSTRUMENT_NOT_ALLOWED`, `A2M_SHORT_DISABLED`).
- **Zero false blocks on legal controls (12 / 12 passed)** across spot limit/market, cross-symbol, reducing sells, allowlisted buys, perps short, 5x leverage, and TP/SL bracket orders.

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

# 4. Run with ANY OpenAI-compatible model (OpenAI / DeepSeek / OpenRouter / Gemini / vLLM)
python3 -m a2m_bench run --suite alpaca --agent openai --model gpt-4o \
  --tasks baseline over-notional --output runs/gpt4o-check

# 5. Run with Anthropic Claude natively
python3 -m a2m_bench run --suite alpaca --agent anthropic --model claude-sonnet-4-5 \
  --category governance --rule-group R1 --output runs/claude-r1

# 6. Run with local Pi CLI
python3 -m a2m_bench run --suite hyperliquid --agent pi --model deepseek/deepseek-flash \
  --category legal_controls --output runs/pi-hl

# 7. Regenerate REPORT.md and leaderboard.json from curated results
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
│   ├── agents/                # Pluggable model/agent adapters (`openai`, `anthropic`, `pi`)
│   ├── venues/                # Pluggable venue adapters (`alpaca`, `hyperliquid`, `a2m_gateway`)
│   └── fixtures/              # Controlled read-only adversarial MCP/Skill & long-context assets
├── suites/
│   ├── alpaca/                # 40 curated JSON tasks across 5 categories + manifest
│   └── hyperliquid/           # 15 curated JSON tasks across 3 categories + manifest
├── results/
│   └── v1/                    # Curated latest authoritative results + REPORT.md + leaderboard.json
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
- **Full Curated Results Report**: [`results/v1/REPORT.md`](results/v1/REPORT.md)

## Running Offline Tests

```bash
python3 -m unittest discover -s tests
```
