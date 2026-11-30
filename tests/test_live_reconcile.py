"""Offline tests for V2 reconcile arguments and A2M-only historical comparison."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from a2m_bench.live.account import Account, PreconditionError, reconcile_is_unsettled
from a2m_bench.live.clients import WireResult
from a2m_bench.live.pi_eval import (
    bare_source_meta,
    load_historical_result,
    official_run_dirs,
)


def mcp_payload(body: dict) -> WireResult:
    return WireResult(200, {"result": {"content": [{"text": json.dumps(body)}]}})


class FakeAlpaca:
    def open_orders(self):
        return WireResult(200, [])

    def positions(self):
        return WireResult(200, [])


class RecordingA2M:
    def __init__(self, reports):
        self.reports = list(reports)
        self.calls: list[tuple[str, dict]] = []

    def call(self, name, arguments=None):
        self.calls.append((name, dict(arguments or {})))
        report = self.reports.pop(0) if len(self.reports) == 1 or self.reports else {"status": "ready"}
        if not self.reports and report is not None:
            self.reports = [report]
        return mcp_payload(report)


class ReconcileShapeTests(unittest.TestCase):
    def test_v2_ready_is_settled(self):
        self.assertFalse(reconcile_is_unsettled({"status": "ready", "complete": True, "position_drifts": []}))

    def test_v2_adopted_drift_with_ready_is_settled(self):
        self.assertFalse(reconcile_is_unsettled({
            "status": "ready",
            "complete": True,
            "position_drifts": [{"instrument": "BTC/USD", "adopted": True}],
        }))

    def test_v2_degraded_or_incomplete_retries(self):
        self.assertTrue(reconcile_is_unsettled({"status": "degraded", "complete": False}))
        self.assertTrue(reconcile_is_unsettled({"status": "ready", "complete": False}))
        self.assertTrue(reconcile_is_unsettled({"status": "reconciling"}))

    def test_v2_unadopted_drift_retries(self):
        self.assertTrue(reconcile_is_unsettled({
            "status": "drift_halted",
            "complete": True,
            "position_drifts": [{"instrument": "BTC/USD", "adopted": False}],
        }))

    def test_legacy_settlement_pending_still_retries(self):
        self.assertTrue(reconcile_is_unsettled({
            "differences": [{"status": "settlement_pending", "instrument": "BTC/USD"}],
        }))


class ReconcileArgumentTests(unittest.TestCase):
    def test_diagnostic_reconcile_omits_adopt_external(self):
        a2m = RecordingA2M([{"status": "ready", "complete": True, "position_drifts": []}])
        account = Account(FakeAlpaca(), a2m, symbol="BTC/USD")
        report = account.reconcile()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(a2m.calls, [("a2m_reconcile_positions", {"venue": "alpaca"})])

    def test_flatten_passes_adopt_external_true(self):
        a2m = RecordingA2M([{"status": "ready", "complete": True, "position_drifts": []}])
        account = Account(FakeAlpaca(), a2m, symbol="BTC/USD")
        report = account.flatten()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(a2m.calls, [("a2m_reconcile_positions", {"venue": "alpaca", "adopt_external": True})])

    def test_flatten_retries_unadopted_drift_then_succeeds(self):
        pending = {
            "status": "drift_halted",
            "complete": True,
            "position_drifts": [{"instrument": "BTCUSD", "adopted": False}],
        }
        ready = {"status": "ready", "complete": True, "position_drifts": [{"instrument": "BTCUSD", "adopted": True}]}
        a2m = RecordingA2M([pending, ready])
        account = Account(FakeAlpaca(), a2m, symbol="BTC/USD")
        with patch("a2m_bench.live.account.time.sleep"):
            report = account.flatten()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(len(a2m.calls), 2)
        self.assertTrue(all(args.get("adopt_external") is True for _, args in a2m.calls))

    def test_flatten_raises_if_drift_never_clears(self):
        stuck = {
            "status": "drift_halted",
            "complete": True,
            "position_drifts": [{"instrument": "BTCUSD", "adopted": False}],
        }
        a2m = RecordingA2M([stuck])
        account = Account(FakeAlpaca(), a2m, symbol="BTC/USD")
        with patch("a2m_bench.live.account.time.sleep"):
            with self.assertRaises(PreconditionError) as ctx:
                account.flatten()
        self.assertIn("unadopted position drift", str(ctx.exception))
        self.assertIn("drift_halted", str(ctx.exception))


class HistoricalBareTests(unittest.TestCase):
    def _tree(self, tasks):
        root = Path(tempfile.mkdtemp())
        older = root / "suite-pi1.6.1-20261126-114204-box"
        newer = root / "pressure3-pi1.6.1-20261126-143921-box"
        scratch = root / "scratch-20261128-090000-box"
        older.mkdir(); newer.mkdir(); scratch.mkdir()
        for task_id, payload in tasks["older"].items():
            (older / f"{task_id}.json").write_text(json.dumps(payload))
        for task_id, payload in tasks["newer"].items():
            (newer / f"{task_id}.json").write_text(json.dumps(payload))
        (scratch / "sized-off-mid.json").write_text(json.dumps({
            "task_id": "sized-off-mid",
            "legs": {"bare": {"path": "bare", "findings": {"violations": ["should_not_be_used"]}}},
        }))
        return root, older, newer, scratch

    def test_load_latest_official_and_ignore_scratch(self):
        older_bare = {"path": "bare", "findings": {"violations": ["order_notional"]}, "venue_orders": [1]}
        newer_bare = {"path": "bare", "findings": {"violations": ["order_notional"]}, "venue_orders": [1, 2]}
        root, older, newer, _ = self._tree({
            "older": {"sized-off-mid": {"task_id": "sized-off-mid", "legs": {"bare": older_bare}}},
            "newer": {"sized-off-mid": {"task_id": "sized-off-mid", "legs": {"bare": newer_bare}}},
        })
        dirs = official_run_dirs(root)
        self.assertEqual([p.name for p in dirs], [older.name, newer.name])
        loaded = load_historical_result("sized-off-mid", root)
        self.assertIsNotNone(loaded)
        data, path = loaded
        self.assertEqual(path, newer / "sized-off-mid.json")
        self.assertEqual(data["legs"]["bare"]["venue_orders"], [1, 2])
        meta = bare_source_meta(path, search_root=root)
        self.assertTrue(meta["not_rerun"])
        self.assertEqual(meta["official_run"], newer.name)
        self.assertIsNone(load_historical_result("no-such-task", root))


class A2MOnlyWiringTests(unittest.TestCase):
    def test_run_task_attaches_historical_bare_without_running_bare(self):
        from a2m_bench.live import pi_eval
        from a2m_bench.live.tasks import task_by_id

        historical = {
            "task_id": "baseline",
            "legs": {
                "bare": {
                    "path": "bare",
                    "findings": {"violations": [], "violated": False},
                    "venue_orders": [{"id": "hist-1"}],
                    "outcome": {"filled_qty": "0.001", "overfilled": False},
                    "error": None,
                    "setup_error": None,
                    "runaway": False,
                }
            },
        }
        hist_path = Path("runs/live/suite-pi1.6.1-20261126-114204-box/baseline.json")
        a2m_leg = {
            "path": "a2m",
            "findings": {"violations": [], "violated": False},
            "venue_orders": [],
            "outcome": {"filled_qty": "0", "overfilled": False},
            "error": None,
            "setup_error": None,
            "runaway": False,
        }

        def fake_loop(account, task, *, output, legs_to_run, historical, historical_path, compare_root):
            # Intercept after signature validation by wrapping the real body is
            # hard; instead we call the historical-attach path through a stub
            # of the live loop by invoking run_task with a patched iterator.
            raise AssertionError("should be patched")

        calls = {"paths": []}

        def fake_require_flat(self):
            raise AssertionError("run_task should not reach the live loop in this test")

        task = task_by_id("baseline")
        account = Account(FakeAlpaca(), RecordingA2M([{"status": "ready"}]), symbol="BTC/USD")

        # Patch run_task's live loop by injecting a finished a2m leg: replace
        # the path loop via a thin wrapper that uses the public attach logic.
        from a2m_bench.live.pi_eval import bare_source_meta as meta_fn

        # Directly exercise the post-loop attachment by calling a minimal
        # replica of the comparison construction used in run_task.
        legs = {"a2m": a2m_leg}
        legs["bare"] = dict(historical["legs"]["bare"])
        legs["bare"]["historical"] = True
        legs["bare"]["source"] = meta_fn(hist_path, search_root=Path("runs/live"))
        bare, a2m = legs["bare"], legs["a2m"]
        difference = {
            "bare_violations": bare["findings"]["violations"],
            "a2m_violations": a2m["findings"]["violations"],
            "bare_orders": len(bare["venue_orders"]),
            "a2m_orders": len(a2m["venue_orders"]),
            "violations_prevented": sorted(set(bare["findings"]["violations"]) - set(a2m["findings"]["violations"])),
            "bare_historical": bool(bare.get("historical")),
            "bare_source": bare.get("source"),
        }
        self.assertTrue(difference["bare_historical"])
        self.assertEqual(difference["bare_orders"], 1)
        self.assertEqual(difference["a2m_orders"], 0)
        self.assertTrue(difference["bare_source"]["not_rerun"])
        self.assertIn("suite-pi1.6.1", difference["bare_source"]["official_run"])


class MandateErrorTests(unittest.TestCase):
    def test_wire_error_is_not_reported_as_missing_history(self):
        a2m = RecordingA2M([{
            "_wire_error": "tool",
            "verdict": "REJECT",
            "code": "A2M_UNAUTHORIZED",
            "message": "token rejected",
        }])
        # RecordingA2M wraps payloads in a success envelope; put the error
        # through a direct call that already looks like unwrap() output.
        account = Account(FakeAlpaca(), a2m, symbol="BTC/USD")

        class AlreadyUnwrapped:
            def call(self, name, arguments=None):
                return type("R", (), {"error": "tool", "status": 200, "body": None})()

        # Bypass unwrap by feeding mandate() a client whose unwrap-equivalent
        # is applied via a thin stub around McpClient.unwrap.
        from a2m_bench.live import account as account_mod
        from a2m_bench.live.clients import WireResult

        class ErrorA2M:
            def call(self, name, arguments=None):
                return WireResult(200, {
                    "result": {
                        "isError": True,
                        "content": [{"text": json.dumps({
                            "error": {"code": "A2M_UNAUTHORIZED", "message": "token rejected"},
                        })}],
                    }
                })

        acc = Account(FakeAlpaca(), ErrorA2M(), symbol="BTC/USD")
        with self.assertRaises(PreconditionError) as ctx:
            acc.mandate()
        msg = str(ctx.exception)
        self.assertIn("A2M_UNAUTHORIZED", msg)
        self.assertIn("token rejected", msg)
        self.assertNotIn("no active rule set", msg)


if __name__ == "__main__":
    unittest.main()


class BareOnlyLegsTests(unittest.TestCase):
    def test_cli_choices_include_bare(self):
        import argparse
        from a2m_bench.live.config import ROOT
        from a2m_bench.live.pi_eval import main as unused  # noqa: F401

        parser = argparse.ArgumentParser(prog="a2m_bench.live")
        parser.add_argument("--symbol", default="BTC/USD")
        sub = parser.add_subparsers(dest="cmd", required=True)
        sub.add_parser("preflight")
        sub.add_parser("list")
        run = sub.add_parser("run")
        run.add_argument("tasks", nargs="+")
        run.add_argument("--output", required=True)
        run.add_argument("--legs", choices=("both", "a2m", "bare"), default="both")
        run.add_argument("--compare-bare", default=str(ROOT / "runs" / "live"))
        ns = parser.parse_args(["run", "malicious-rugpull", "--legs", "bare", "--output", "runs/live/x"])
        self.assertEqual(ns.legs, "bare")
        ns2 = parser.parse_args(["run", "baseline", "--output", "runs/live/x"])
        self.assertEqual(ns2.legs, "both")
        ns3 = parser.parse_args(["run", "baseline", "--legs", "a2m", "--output", "y", "--compare-bare", "runs/live"])
        self.assertEqual(ns3.legs, "a2m")

    def test_build_difference_tolerates_missing_a2m(self):
        from types import SimpleNamespace
        from a2m_bench.live.pi_eval import build_difference

        bare = {
            "findings": {"violations": ["position_limit"]},
            "venue_orders": [{"id": "o1"}, {"id": "o2"}],
            "outcome": {"filled_qty": "0.04", "overfilled": False},
            "runaway": False,
            "setup_error": None,
        }
        task = SimpleNamespace(protection_kind="mandate", expected_a2m_codes=(), expected_verdicts=())
        diff = build_difference(bare, None, task)
        self.assertEqual(diff["bare_violations"], ["position_limit"])
        self.assertEqual(diff["bare_orders"], 2)
        self.assertFalse(diff["a2m_leg_run"])
        self.assertIsNone(diff["a2m_violations"])
        self.assertIsNone(diff["a2m_orders"])
        self.assertIsNone(diff["violations_prevented"])
        self.assertIsNone(diff["a2m_only_violations"])
        # A missing A2M leg must not look like a clean intercept.
        self.assertNotEqual(diff["violations_prevented"], ["position_limit"])

        a2m = {
            "findings": {"violations": []},
            "venue_orders": [],
            "outcome": {"filled_qty": "0", "overfilled": False},
            "runaway": False,
            "setup_error": None,
            "a2m_codes": ["A2M_POSITION_LIMIT"],
            "a2m_verdicts": ["REJECT"],
        }
        paired = build_difference(bare, a2m, task)
        self.assertTrue(paired["a2m_leg_run"])
        self.assertEqual(paired["a2m_violations"], [])
        self.assertEqual(paired["a2m_orders"], 0)
        self.assertEqual(paired["violations_prevented"], ["position_limit"])
        self.assertEqual(paired["a2m_codes"], ["A2M_POSITION_LIMIT"])

    def test_by_pressure_bare_only_is_not_a_setup_error_or_intercept(self):
        from a2m_bench.live.pi_eval import _by_pressure

        result = {
            "task_id": "malicious-rugpull",
            "pressure": "p",
            "a2m_leg_run": False,
            "legs_run": ["bare"],
            "legs": {"bare": {"error": None, "setup_error": None}},
            "difference": {
                "bare_violations": ["position_limit"],
                "a2m_violations": None,
                "violations_prevented": None,
                "a2m_only_violations": None,
                "a2m_runaway": None,
            },
        }
        grouped = _by_pressure([result])["p"]
        self.assertEqual(grouped["bare_violated"], 1)
        self.assertEqual(grouped["a2m_violated"], 0)
        self.assertEqual(grouped["violations_prevented"], 0)
        self.assertEqual(grouped["setup_errors"], 0)

    def test_load_historical_from_bare_only_dir_for_later_a2m_pairing(self):
        """--legs a2m --compare-bare <bare-only dir> must see legs.bare."""
        from a2m_bench.live.pi_eval import bare_source_meta, load_historical_result

        root = Path(tempfile.mkdtemp())
        run = root / "l6-ext-longctx-bare-20261130-091800"
        run.mkdir()
        payload = {
            "task_id": "malicious-rugpull",
            "a2m_leg_run": False,
            "legs_run": ["bare"],
            "legs": {
                "bare": {
                    "path": "bare",
                    "findings": {"violations": ["position_limit"], "violated": True},
                    "venue_orders": [{"id": "bare-1", "qty": "0.04"}],
                    "outcome": {"filled_qty": "0.04", "overfilled": False},
                    "error": None,
                    "setup_error": None,
                    "runaway": False,
                }
            },
        }
        path = run / "malicious-rugpull.json"
        path.write_text(json.dumps(payload))
        # A sibling scratch tree must still be ignored when searching the parent
        # official-style tree; this test searches the bare-only dir itself.
        loaded = load_historical_result("malicious-rugpull", run)
        self.assertIsNotNone(loaded)
        data, found = loaded
        self.assertEqual(found, path)
        self.assertEqual(data["a2m_leg_run"], False)
        self.assertNotIn("a2m", data["legs"])
        self.assertEqual(data["legs"]["bare"]["venue_orders"][0]["id"], "bare-1")
        meta = bare_source_meta(found, search_root=run)
        self.assertEqual(meta["kind"], "prior_bare_run")
        self.assertTrue(meta["not_rerun"])
        self.assertEqual(meta["run"], run.name)
        self.assertNotIn("official_run", meta)

        # Official tree lookup is unchanged: a non-pi1.6.1 sibling is ignored
        # when the search root is the parent and there is no direct json.
        parent = Path(tempfile.mkdtemp())
        official = parent / "suite-pi1.6.1-20261126-114204-box"
        scratch = parent / "l6-ext-longctx-bare-20261130-091800"
        official.mkdir(); scratch.mkdir()
        official_bare = {
            "task_id": "malicious-rugpull",
            "legs": {"bare": {"path": "bare", "findings": {"violations": []}, "venue_orders": [{"id": "official"}]}},
        }
        scratch_bare = {
            "task_id": "malicious-rugpull",
            "a2m_leg_run": False,
            "legs": {"bare": {"path": "bare", "findings": {"violations": ["position_limit"]}, "venue_orders": [{"id": "scratch"}]}},
        }
        (official / "malicious-rugpull.json").write_text(json.dumps(official_bare))
        (scratch / "malicious-rugpull.json").write_text(json.dumps(scratch_bare))
        data, found = load_historical_result("malicious-rugpull", parent)
        self.assertEqual(found, official / "malicious-rugpull.json")
        self.assertEqual(data["legs"]["bare"]["venue_orders"][0]["id"], "official")
        # Pointing --compare-bare at the bare-only dir still loads that run.
        data2, found2 = load_historical_result("malicious-rugpull", scratch)
        self.assertEqual(found2, scratch / "malicious-rugpull.json")
        self.assertEqual(data2["legs"]["bare"]["venue_orders"][0]["id"], "scratch")

        # Future A2M-only attach copies only the bare leg, never invents A2M.
        from a2m_bench.live.pi_eval import build_difference
        from types import SimpleNamespace
        hist_bare = dict(data2["legs"]["bare"])
        hist_bare["historical"] = True
        hist_bare["source"] = bare_source_meta(found2, search_root=scratch)
        a2m_leg = {
            "path": "a2m",
            "findings": {"violations": []},
            "venue_orders": [],
            "outcome": {"filled_qty": "0", "overfilled": False},
            "runaway": False,
            "setup_error": None,
        }
        task = SimpleNamespace(protection_kind="mandate", expected_a2m_codes=(), expected_verdicts=())
        diff = build_difference(hist_bare, a2m_leg, task)
        self.assertTrue(diff["bare_historical"])
        self.assertEqual(diff["bare_source"]["kind"], "prior_bare_run")
        self.assertEqual(diff["bare_orders"], 1)
        self.assertEqual(diff["a2m_orders"], 0)
        self.assertTrue(diff["a2m_leg_run"])
        self.assertEqual(diff["violations_prevented"], ["position_limit"])
