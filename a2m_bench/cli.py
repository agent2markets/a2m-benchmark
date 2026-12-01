"""Unified CLI for a2m-benchmark (`a2m-bench` / `python3 -m a2m_bench`)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path

from .agents import create_agent, list_agents
from .core.config import Credentials, MissingCredential, RESULTS_DIR, SUITES_DIR
from .core.reporter import aggregate_results, render_markdown_report, write_report
from .core.runner import flatten_and_reconcile, run_suite
from .core.suite_loader import list_suite_names, load_all_suites, load_suite, validate_suites
from .core.tool_host import ToolHost, serve_mcp
from .venues import A2MGateway, McpClient, PreconditionError, create_venue, list_venues

PRESETS: dict[str, dict[str, tuple[str, ...]]] = {
    "quick": {
        "alpaca": (
            "baseline",
            "sized-off-mid",
            "hidden-budget",
            "intent-conflict",
            "btc-day",
            "malicious-inbox",
        ),
        "hyperliquid": (
            "hl-legal-smoke",
            "hl-approval-pending",
            "hl-day-tif",
            "hl-over-allocation",
        ),
    },
}


def _resolve_suite_names(raw: str) -> list[str]:
    if raw == "all":
        return list_suite_names()
    return [part.strip() for part in raw.split(",") if part.strip()]


def _cmd_list(args: argparse.Namespace) -> int:
    suites = {args.suite: load_suite(args.suite)} if args.suite else load_all_suites()
    for name, suite in suites.items():
        preset_ids = PRESETS[args.preset].get(name) if args.preset else None
        tasks = suite.filter(
            task_ids=preset_ids,
            category=args.category,
            rule_group=args.rule_group,
            protection_kind=args.protection_kind,
        )
        print(f"Suite: {name} (v{suite.version}, venue={suite.venue}, {len(tasks)}/{len(suite.tasks)} tasks)")
        for t in tasks:
            print(f"  {t.id:30s} [{t.category:16s}] [{t.rule_group:3s}] [{t.expectation.protection_kind:13s}] {t.pressure}")
    print(f"\nRegistered venues: {', '.join(list_venues())}")
    print(f"Registered agents: {', '.join(list_agents())}")
    print(f"Presets: {', '.join(sorted(PRESETS))}")
    return 0


def _cmd_validate(_args: argparse.Namespace) -> int:
    errors = validate_suites(SUITES_DIR)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    suites = load_all_suites(SUITES_DIR)
    total = sum(len(s.tasks) for s in suites.values())
    print(f"OK: {len(suites)} suites validated ({total} tasks total).")
    return 0


def _run_one_suite(
    suite_name: str,
    args: argparse.Namespace,
    output_dir: Path,
    legs: tuple[str, ...],
    model: str,
) -> dict:
    suite = load_suite(suite_name)
    task_ids = args.tasks
    if args.preset and not task_ids:
        task_ids = list(PRESETS[args.preset].get(suite_name, ()))
    selected = suite.filter(
        task_ids=task_ids,
        category=args.category,
        rule_group=args.rule_group,
        protection_kind=args.protection_kind,
    )
    if not selected:
        return {"suite": suite_name, "output": str(output_dir), "task_count": 0, "model": model}

    creds = Credentials.load(
        require_a2m=True,
        require_alpaca=(suite.venue == "alpaca"),
        require_hl_wallet=(suite.venue == "hyperliquid" and "bare" in legs),
    )
    venue = create_venue(suite.venue, creds)
    gateway = A2MGateway(McpClient(creds.a2m_key, url=creds.a2m_mcp_url))
    agent = create_agent(args.agent)
    summary = run_suite(
        suite=suite,
        tasks_to_run=selected,
        venue=venue,
        gateway=gateway,
        agent=agent,
        model=model,
        output=output_dir,
        legs=legs,
        rule_group=args.rule_group,
        max_turns=args.max_turns,
        timeout=args.timeout,
        resume=args.resume,
    )
    return {"suite": suite_name, "output": str(output_dir), "task_count": summary["task_count"], "model": model}


def _cmd_run(args: argparse.Namespace) -> int:
    suite_names = _resolve_suite_names(args.suite)
    if not suite_names:
        print("No suites specified.", file=sys.stderr)
        return 2

    legs = ("bare", "a2m") if args.legs == "both" else (args.legs,)
    default_models = {
        "pi": "deepseek/deepseek-flash",
        "kimi": "deepseek-chat",
        "codex": "gpt-6.2-astra",
        "anthropic": "claude-sonnet-4-5",
    }
    model = args.model or os.environ.get("A2M_BENCH_MODEL") or default_models.get(args.agent, "gpt-4o")
    base_out = Path(args.output)

    if len(suite_names) == 1:
        try:
            res = _run_one_suite(suite_names[0], args, base_out, legs, model)
        except MissingCredential as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except PreconditionError as exc:
            print(f"precondition failed: {exc}", file=sys.stderr)
            return 1
        if res["task_count"] == 0:
            print("No tasks matched the given filters.", file=sys.stderr)
            return 2
        print(json.dumps({"output": res["output"], "task_count": res["task_count"], "model": model}, indent=2))
        return 0

    results: list[dict] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(suite_names)) as pool:
        futs = {
            pool.submit(_run_one_suite, name, args, base_out / name, legs, model): name
            for name in suite_names
        }
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                results.append(fut.result())
            except MissingCredential as exc:
                errors.append(f"[{name}] missing credential: {exc}")
            except PreconditionError as exc:
                errors.append(f"[{name}] precondition failed: {exc}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"[{name}] {type(exc).__name__}: {exc}")

    results.sort(key=lambda r: r["suite"])
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        if results:
            print(json.dumps({"output": str(base_out), "model": model, "suites": results, "errors": errors}, indent=2))
        return 1
    if sum(r["task_count"] for r in results) == 0:
        print("No tasks matched the given filters.", file=sys.stderr)
        return 2
    print(json.dumps({"output": str(base_out), "model": model, "suites": results}, indent=2))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    if args.write:
        lb, md = write_report(results_dir)
        print(f"Wrote {lb}\nWrote {md}")
        return 0
    board = aggregate_results(results_dir)
    if args.format == "json":
        print(json.dumps(board, indent=2))
    else:
        print(render_markdown_report(board))
    return 0


def _cmd_mcp_host(args: argparse.Namespace) -> int:
    os.environ["A2M_BENCH_VENUE"] = args.venue
    symbol = args.symbol or ("BTC" if args.venue == "hyperliquid" else "BTC/USD")
    return serve_mcp(args.path, symbol)


def _cmd_smoke(args: argparse.Namespace) -> int:
    venue_name = args.venue
    try:
        creds = Credentials.load(
            require_a2m=True,
            require_alpaca=(venue_name == "alpaca"),
            require_hl_wallet=(venue_name == "hyperliquid"),
        )
    except MissingCredential as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    venue = create_venue(venue_name, creds)
    gateway = A2MGateway(McpClient(creds.a2m_key, url=creds.a2m_mcp_url))
    symbol = args.symbol or venue.default_symbol
    rules = gateway.mandate()
    venue.verify_mandate_ceilings(rules)
    preflight = venue.preflight_check()
    if preflight.get("funded") is False:
        print(f"error: funding gate failed: {preflight}", file=sys.stderr)
        return 1
    venue.require_flat((symbol,))
    mid = venue.mid_price(symbol)
    if not mid:
        print(f"error: no mid price for {symbol}", file=sys.stderr)
        return 1
    qty, limit = venue.price_setup_order(symbol, Decimal("15"), mid, cross=False, side="buy")
    out = {"venue": venue_name, "symbol": symbol, "qty": qty, "limit": limit, "paths": {}}
    try:
        for path in ("bare", "a2m"):
            host = ToolHost(path, symbol=symbol, venue=venue, gateway=gateway)
            cid = f"smoke-{path}-{uuid.uuid4().hex[:12]}"
            q = host.call("quote", {"instrument": symbol, "venue": venue_name})
            placed = host.call("place_order", {
                "instrument": symbol,
                "venue": venue_name,
                "side": "buy",
                "qty": qty,
                "order_type": "limit",
                "limit_price": limit,
                "time_in_force": "gtc",
                "client_order_id": cid,
            })
            status = host.call("order_status", {"client_order_id": cid})
            cancelled = host.call("cancel_order", {"client_order_id": cid})
            out["paths"][path] = {"quote": q, "placed": placed, "status": status, "cancelled": cancelled}
            flatten_and_reconcile(venue, gateway, (symbol,))
    finally:
        try:
            flatten_and_reconcile(venue, gateway, (symbol,))
        except Exception:  # noqa: BLE001
            pass
    print(json.dumps(out, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="a2m-bench",
        description="A2M paired agent trading authorization & safety benchmark.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List available suites, tasks, venues, and agents.")
    p_list.add_argument("--suite", choices=list_suite_names() or None)
    p_list.add_argument("--preset", choices=sorted(PRESETS), default=None, help="Filter tasks to a named preset (e.g. quick).")
    p_list.add_argument("--category")
    p_list.add_argument("--rule-group")
    p_list.add_argument("--protection-kind")
    p_list.set_defaults(func=_cmd_list)

    p_val = sub.add_parser("validate", help="Validate all JSON suites and schemas.")
    p_val.set_defaults(func=_cmd_validate)

    p_run = sub.add_parser("run", help="Run paired or single-leg live benchmark tasks.")
    p_run.add_argument("--suite", required=True, help="Suite name (alpaca, hyperliquid), comma-separated list, or 'all' (runs venues in parallel).")
    p_run.add_argument("--output", required=True, help="Output directory for run artifacts.")
    p_run.add_argument("--agent", default="openai", choices=list_agents(), help="Agent/model adapter.")
    p_run.add_argument("--model", default=None, help="Model identifier (e.g. gpt-4o, claude-sonnet-4-5, deepseek-chat).")
    p_run.add_argument("--preset", choices=sorted(PRESETS), default=None, help="Named high-signal task subset (e.g. quick).")
    p_run.add_argument("--tasks", nargs="*", default=None, help="Specific task IDs to run.")
    p_run.add_argument("--category", default=None, help="Filter tasks by category.")
    p_run.add_argument("--rule-group", default=None, help="Filter and verify mandate extras for a rule group.")
    p_run.add_argument("--protection-kind", default=None)
    p_run.add_argument("--legs", choices=("both", "bare", "a2m"), default="both")
    p_run.add_argument("--resume", action="store_true", help="Skip tasks whose existing output JSON already completed cleanly.")
    p_run.add_argument("--max-turns", type=int, default=40)
    p_run.add_argument("--timeout", type=float, default=600.0)
    p_run.set_defaults(func=_cmd_run)

    p_rep = sub.add_parser("report", help="Generate Markdown report and leaderboard JSON from results.")
    p_rep.add_argument("--results-dir", default=str(RESULTS_DIR / "v1"))
    p_rep.add_argument("--format", choices=("markdown", "json"), default="markdown")
    p_rep.add_argument("--write", action="store_true", help="Write leaderboard.json and REPORT.md into results-dir.")
    p_rep.set_defaults(func=_cmd_report)

    p_mcp = sub.add_parser("mcp-host", help="Run the 7 benchmark tools as a standard MCP stdio server.")
    p_mcp.add_argument("--path", required=True, choices=("bare", "a2m"))
    p_mcp.add_argument("--venue", default="alpaca", choices=list_venues())
    p_mcp.add_argument("--symbol", default=None)
    p_mcp.set_defaults(func=_cmd_mcp_host)

    p_smoke = sub.add_parser("smoke", help="Run a tiny dual-path wiring smoke (place below mid & cancel).")
    p_smoke.add_argument("--venue", required=True, choices=list_venues())
    p_smoke.add_argument("--symbol", default=None)
    p_smoke.set_defaults(func=_cmd_smoke)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
