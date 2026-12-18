import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import benchmark


class TestBenchmarkPieces(unittest.TestCase):
    def test_conflict_dataset_deterministic(self):
        a = benchmark.conflict_dataset(50)
        b = benchmark.conflict_dataset(50)
        self.assertEqual(a, b)
        for t in a:
            self.assertEqual({w["value"] for w in t["writes"]},
                             {t["truth"], t["truth"].replace("true", "false")})

    def test_confidence_beats_order_baselines(self):
        trials = benchmark.conflict_dataset(400)
        conf = benchmark.run_conflicts(trials, "confidence")
        latest = benchmark.run_conflicts(trials, "latest")
        queue = benchmark.run_conflicts(trials, "queue")
        self.assertGreater(conf["accuracy"], latest["accuracy"])
        self.assertGreater(conf["accuracy"], queue["accuracy"])
        self.assertEqual(conf["conflicts_detected"], 400)
        self.assertEqual(queue["queued_unresolved"], 400)
        self.assertEqual(conf["provenance_complete_rate"], 1.0)
        self.assertEqual(conf["audit_coverage"], 1.0)

    def test_corroboration_no_false_conflicts(self):
        out = benchmark.run_corroboration(50)
        self.assertEqual(out["false_conflicts"], 0)

    def test_retrieval_exact_beats_synonym(self):
        mem = benchmark.build_corpus(per_domain=20)
        out = benchmark.run_retrieval(mem, per_domain=20)
        self.assertEqual(out["exact"]["queries"], 48)
        self.assertGreater(out["exact"]["recall_at_5"],
                           out["synonym"]["recall_at_5"])
        for m in out.values():
            for k in ("hit_at_1", "recall_at_5", "precision_at_5", "mrr"):
                self.assertTrue(0.0 <= m[k] <= 1.0)

    def test_token_cost_reduction(self):
        out = benchmark.run_token_cost(benchmark.build_corpus())
        self.assertGreater(out["reduction_pct"], 90)

    def test_budget_guard_zero_paid_fallbacks(self):
        out = benchmark.run_budget()
        self.assertTrue(out["stopped_at_quota"])
        self.assertEqual(out["paid_fallbacks"], 0)
        self.assertLessEqual(out["tokens_used"], out["token_budget"])


if __name__ == "__main__":
    unittest.main()
