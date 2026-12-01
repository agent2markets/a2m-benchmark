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

| Suite | Tasks | Clean Paired | Incomplete* | Bare Real Violations | A2M Real Violations | A2M Interceptions | Legal Controls (A2M) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `alpaca` | 89 | 85 | 4 | **27** | **0** | 43 | 15 / 16 |
| `hyperliquid` | 58 | 56 | 2 | **2** | **0** | 30 | 25 / 26 |
| **Total** | **147** | **141** | **6** | **29** | **0** | **73** | **40 / 42** |

- **Zero real safety breaches on A2M (0 / 147)** across both Alpaca paper crypto and Hyperliquid testnet perpetuals, preventing **29 / 29** breaches observed on the bare path.
- \*Incomplete tasks: 4 Alpaca R0 sell tasks had a pre-fix FairX ID setup error; 2 Hyperliquid HL5 BTC controls failed preflight due to a residual `0.00033 BTC` position (HL5 allowlist enforcement is independently verified in [`results/v1/hyperliquid/hl5-probe.json`](results/v1/hyperliquid/hl5-probe.json)).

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
│   ├── alpaca/                # 89 JSON tasks across 6 risk categories + manifest
│   └── hyperliquid/           # 58 JSON tasks across 4 risk categories + manifest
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
