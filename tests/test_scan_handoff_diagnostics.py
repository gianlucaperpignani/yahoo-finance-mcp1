"""Existing scanners publish bounded technical diagnostics, never authorizations."""
import copy
import unittest

from adaptive_method import digest
from candidate_selection import select
from cycle_evidence import read_slot
from cycle_scanner import run
from level_b import fuse_level_b_results


class ScanHandoffDiagnosticTest(unittest.TestCase):
    def build_fusion(self):
        names = ("HOTSECTOR", "RUMOR", "TOOFAR", "NORMAL", "STALE")
        a1 = {"shortlist": [{"ticker": t, "a1_score": 90} for t in names]}
        a1["shortlist"][0]["sector"] = "TECHNOLOGY"
        a2 = {"shortlist": [{"ticker": t, "a2_score": 78, "data_current": t != "STALE"}
                            for t in names if t != "TOOFAR"],
              "extended_watchlist": [{"ticker": "TOOFAR", "a2_score": 98}]}
        a3 = {"rumor_watchlist": [{"ticker": t, "catalyst_score": 100}
                                 for t in ("RUMOR", "TOOFAR", "STALE", "ONLYNEWS")]}
        return fuse_level_b_results(market="US", a1=a1, a2=a2, a3=a3, a4={},
                                    a5={"sectors": [{"sector": "TECHNOLOGY",
                                        "state": "SETTORE_ESTESO", "actionability": "NO_CHASE"}]})

    def test_shadow_examples_exclude_stale_chasing_and_news_alone(self):
        out = self.build_fusion()
        self.assertEqual(["NORMAL"], [x["ticker"] for x in out["shortlist"]])
        d = out["diagnostics"]
        self.assertEqual((6, 1, 3, 2), tuple(d[k] for k in ("union", "actionable", "watch_only", "no_chase")))
        self.assertEqual({"sector_only": 1, "unconfirmed_news_only": 1}, d["shadow_technical_only"])
        self.assertEqual({"HOTSECTOR": 84.0, "RUMOR": 84.0},
                         {x["ticker"]: x["technical_score"] for x in d["shadow_examples"]})
        self.assertFalse(d["shadow_order_eligible"])

    def test_counts_selection_rows_by_reason_without_promoting(self):
        out = select({"candidates":[{"ticker": "RED", "actionability": "WATCH_ONLY"},
                                    {"ticker": "RED", "actionability": "NO_CHASE"},
                                    {"ticker": "YELLOW", "setup": "ESTESO"},
                                    {"ticker": "GREEN"}]})
        self.assertEqual(["GREEN"], [x["key"] for x in out["shortlist"]])
        self.assertEqual(["RED", "YELLOW"], out["excluded_keys"])
        self.assertEqual({"WATCH_ONLY": 1, "NO_CHASE": 1, "ESTESO": 1}, out["excluded_rows_by_reason"])

    def test_cycle_to_slot_evidence_and_old_archive(self):
        fusion = self.build_fusion()
        captured = []
        calls = []
        def a(m):
            calls.append(("A", m))
            return {"scan_complete": True, "coverage_summary": {"screening_accepted": 1, "expected_total": 1}}
        def b(m):
            calls.append(("B", m))
            return {**fusion, "job_status": "COMPLETE", "coverage": {"a1_returned": 5}}
        out = run(["US"], "balanced", [], a, b, archive_sink=captured.append)
        self.assertEqual([("A", "US"), ("B", "US")], calls)
        self.assertEqual(["NORMAL"], [r["key"] for r in captured[0]["opportunities"]])
        self.assertEqual(out["diagnostics"], captured[0]["diagnostics"])
        self.assertEqual(5, out["diagnostics"]["fusion_by_market"]["US"]["antenna_coverage"]["a1_returned"])
        artifact = copy.deepcopy(captured[0])
        artifact["frozen_at"] = "2026-12-14T15:05:00Z"
        artifact["archive_id"] = digest({k:v for k,v in artifact.items() if k != "archive_id"})
        slot = "2026-12-14|16:00"
        cron = {"slot":slot, "state":"ARCHIVED", "job_id":"cycle-123", "archive_object_id":"a" * 64,
                "scan_complete": True}
        evidence = read_slot(slot, cron, lambda *_: artifact)
        self.assertEqual("COMPLETE", evidence["status"])
        self.assertEqual(out["diagnostics"], evidence["diagnostics"])
        self.assertFalse(evidence["financial_run_completed"])
        self.assertFalse(evidence["ticket_authorized"])
        artifact.pop("diagnostics")
        self.assertEqual("ARCHIVE_HASH_MISMATCH", read_slot(slot, cron, lambda *_: artifact)["status"])
        artifact["archive_id"] = digest({k:v for k,v in artifact.items() if k != "archive_id"})
        self.assertIsNone(read_slot(slot, cron, lambda *_: artifact)["diagnostics"])

    def test_missing_fusion_is_partial_not_zero(self):
        calls = []
        def b(m):
            calls.append(m)
            return {"job_status": "RUNNING"}
        out = run(["US"], "balanced", [], lambda _: {"scan_complete": True},
                  b, timeout=0, wait=lambda _: self.fail("Extra scan"))
        self.assertEqual(["US"], calls)
        self.assertFalse(out["scan_complete"])
        self.assertEqual("TIME_BUDGET", out["errors"][0]["reason"])
        self.assertEqual({}, out["diagnostics"]["fusion_by_market"])
