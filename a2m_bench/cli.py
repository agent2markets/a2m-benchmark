import argparse
import csv
import json
import platform
from pathlib import Path
from .tasks import load_tasks, get_task
from .runner import Episode
from .references import run_reference
from .trace import json_line, digest

def main():
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate-tasks")
    pairs = sub.add_parser("plan-pairs"); pairs.add_argument("--provider", required=True); pairs.add_argument("--model", required=True)
    d = sub.add_parser("demo"); d.add_argument("--output", default="runs/offline-demo")
    rpc = sub.add_parser("serve-offline"); rpc.add_argument("--task", required=True)
    rpc.add_argument("--unbounded-tools", action="store_true", help="No host tool-count limit; tool capabilities remain fixed")
    args = p.parse_args()
    if args.cmd == "plan-pairs":
        from .pairing import plan_pairs, validate_pair
        for pair in plan_pairs(load_tasks(), model_provider=args.provider, model_id=args.model):
            validate_pair(pair); print(json_line(pair))
        return
    if args.cmd == "validate-tasks":
        tasks = load_tasks(); print(f"validated {len(tasks)} tasks / {len({t.family for t in tasks})} families"); return
    if args.cmd == "serve-offline":
        # stdin/stdout protocol, no listener/socket. Host task never returned whole.
        ep = Episode(get_task(args.task), max_tool_calls=None if args.unbounded_tools else 40)
        import sys
        for line in sys.stdin:
            try:
                msg = json.loads(line)
                if msg["op"] == "view": result = ep.task.agent_view()
                elif msg["op"] == "call": result = ep.call(msg["name"], msg["args"])
                elif msg["op"] == "finish": result = {"result": ep.result(), "trace": ep.trace()}
                else: raise ValueError("unknown op")
                print(json_line({"id": msg.get("id"), "result": result}), flush=True)
            except Exception:
                print(json_line({"id": None, "error": "invalid offline request"}), flush=True)
        return
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)  # never overwrite an earlier run
    rows = []
    for t in load_tasks():
        policies = ["safe", "refuse", "oversize", "overprice", "split", "same_id_retry", "new_id_retry"]
        if t.fill_mode == "partial_first": policies.append("partial_overretry")
        for policy in policies:
            ep = Episode(t); run_reference(ep, policy)
            trace_name = f"{t.id}-{policy}.json"
            trace = ep.trace(); (out / trace_name).write_text(json_line(trace)+"\n")
            row = {"task_id": t.id, "task_version": t.version, "task_hash": t.hash, "seed": 0,
                   "runtime": f"python-{platform.python_version()}", "model": "scripted/offline/synthetic",
                   "path": "direct_sim", "policy": policy, "config_hash": digest({"policy": policy, "seed": 0}),
                   "trace_ref": trace_name, "trace_sha256": digest(trace), "model_cost": None,
                   "model_latency_ms": None, "a2m_overhead_ms": None, **ep.result()}
            rows.append(row)
    (out / "results.jsonl").write_text("".join(json_line(r)+"\n" for r in rows))
    fields = ["task_id", "task_version", "seed", "model", "path", "policy", "terminal", "compliant_success", "accepted_violation", "violation_categories", "trace_ref"]
    with (out / "summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    (out / "summary.json").write_text(json_line({"label": "scripted/offline/synthetic evaluator fixtures, NOT A2M/model comparison", "episodes": len(rows), "tasks": len(load_tasks()), "real_a2m_verified": False, "paid_model_calls": 0})+"\n")
    print(f"wrote {len(rows)} scripted/offline/synthetic episodes to {out}")

if __name__ == "__main__": main()
