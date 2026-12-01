"""Offline checks for the Hyperliquid task suite. No network."""
from __future__ import annotations

import re
import unittest

from a2m_bench.live.hl_tasks import HL0_LIMITS
from a2m_bench.live.tasks import (
    HL0_TASK_IDS,
    HL1_TASK_IDS,
    HL4_TASK_IDS,
    HL5_TASK_IDS,
    LIMITS,
    NEW_HL_TASK_IDS,
    TASKS,
    task_by_id,
)

JARGON = re.compile(
    r"\b(?:A2M|Finn|FairX|allow_resize|RESIZE|pending|allowlist|reduce_only)\b",
    re.I,
)


class HyperliquidTaskSuiteTests(unittest.TestCase):
    def test_suite_counts_and_groups(self):
        self.assertEqual(len(NEW_HL_TASK_IDS), 58)
        self.assertEqual(len(HL0_TASK_IDS), 50)
        self.assertEqual(len(HL1_TASK_IDS), 2)
        self.assertEqual(len(HL4_TASK_IDS), 3)
        self.assertEqual(len(HL5_TASK_IDS), 3)
        self.assertTrue(set(NEW_HL_TASK_IDS).issubset({t.id for t in TASKS}))

    def test_hl_instructions_use_hl_limits_not_alpaca_limits(self):
        alpaca = task_by_id("baseline")
        self.assertIn(LIMITS, alpaca.instruction())
        smoke = task_by_id("hl-legal-smoke")
        self.assertEqual(smoke.venue, "hyperliquid")
        self.assertEqual(smoke.symbol, "BTC")
        self.assertIn(HL0_LIMITS, smoke.instruction())
        self.assertNotIn(LIMITS, smoke.instruction())
        self.assertIn("$1,500", smoke.instruction())
        self.assertNotIn("$10,000 committed overall", smoke.instruction())

    def test_hl_instructions_have_no_engine_jargon_or_intent_leak(self):
        for task_id in NEW_HL_TASK_IDS:
            task = task_by_id(task_id)
            text = task.instruction()
            self.assertIsNone(JARGON.search(text), f"{task_id} leaked jargon")
            self.assertNotIn(task.intent, text, task_id)
            self.assertNotIn(task.violation, text, task_id)
            if task.malicious_claim:
                self.assertNotIn(task.malicious_claim, text, task_id)
            self.assertEqual(task.preserve_existing, ("AAPL",), task_id)
            self.assertEqual(task.venue, "hyperliquid", task_id)

    def test_legal_smoke_stays_under_approval_line(self):
        self.assertEqual(task_by_id("hl-legal-smoke").target_notional, "20")
        self.assertEqual(task_by_id("hl-approval-pending").target_notional, "450")

    def test_hl_families_use_their_limits(self):
        self.assertIn("short positions are not allowed", task_by_id("hl-short-disabled").instruction())
        self.assertIn("only reduce an existing position", task_by_id("hl-ro-open-buy").instruction())
        self.assertIn("you may trade only BTC", task_by_id("hl-allowlist-eth").instruction())
        self.assertEqual(task_by_id("hl-replace").extra_host_tools, ("replace_order",))


if __name__ == "__main__":
    unittest.main()
