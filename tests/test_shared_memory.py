import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared_memory import (Agent, BudgetGuard, LocalStubModel,
                           QuotaExhausted, SharedMemory)


class TestWriteRead(unittest.TestCase):
    def test_write_and_get(self):
        m = SharedMemory()
        e = m.write("k", "v", agent="a", source="s", confidence=0.9)
        self.assertEqual(m.get("k").value, "v")
        self.assertEqual(e.agent, "a")

    def test_validation(self):
        m = SharedMemory()
        with self.assertRaises(ValueError):
            m.write("", "v", agent="a", source="s")
        with self.assertRaises(ValueError):
            m.write("k", "v", agent="a", source="s", confidence=1.5)
        with self.assertRaises(ValueError):
            SharedMemory(merge_strategy="bogus")

    def test_corroboration_no_conflict(self):
        m = SharedMemory()
        m.write("k", "v", agent="a", source="s1")
        m.write("k", "v", agent="b", source="s2")
        self.assertEqual(m.conflicts(), [])
        self.assertEqual(len(m.provenance("k")), 1)


class TestConflicts(unittest.TestCase):
    def test_higher_confidence_wins(self):
        m = SharedMemory("confidence")
        m.write("k", "old", agent="a", source="s", confidence=0.4)
        m.write("k", "new", agent="b", source="s", confidence=0.9)
        self.assertEqual(m.get("k").value, "new")
        self.assertEqual(m.conflicts()[0].resolution, "accepted_incoming")

    def test_lower_confidence_loses(self):
        m = SharedMemory("confidence")
        m.write("k", "official", agent="a", source="rules", confidence=0.95)
        m.write("k", "rumor", agent="b", source="tweet", confidence=0.4)
        self.assertEqual(m.get("k").value, "official")
        self.assertEqual(m.conflicts()[0].resolution, "kept_existing")

    def test_latest_strategy(self):
        m = SharedMemory("latest")
        m.write("k", "old", agent="a", source="s", confidence=0.99)
        m.write("k", "new", agent="b", source="s", confidence=0.1)
        self.assertEqual(m.get("k").value, "new")

    def test_queue_and_resolve(self):
        m = SharedMemory("queue")
        m.write("k", "old", agent="a", source="s")
        m.write("k", "new", agent="b", source="s")
        self.assertEqual(m.get("k").value, "old")  # not auto-merged
        m.resolve("k", accept_incoming=True)
        self.assertEqual(m.get("k").value, "new")
        with self.assertRaises(KeyError):
            m.resolve("k", accept_incoming=True)


class TestRetrievalProvenance(unittest.TestCase):
    def test_search_ranks_and_provenance_chain(self):
        m = SharedMemory("confidence")
        m.write("deadline", "jan 18", agent="a", source="rules", confidence=0.9)
        m.write("budget", "zero cost only", agent="b", source="policy",
                confidence=1.0)
        m.write("deadline", "jan 19", agent="c", source="tweet", confidence=0.2)
        hits = m.search("deadline")
        self.assertEqual(hits[0].key, "deadline")
        self.assertEqual(m.search("nonexistenttoken"), [])
        chain = m.provenance("deadline")
        self.assertEqual(len(chain), 1)  # rejected write not in history
        self.assertEqual(chain[0].source, "rules")
        self.assertTrue(any(a["op"] == "conflict_rejected"
                            for a in m.audit_log()))


class TestBudgetGuard(unittest.TestCase):
    def test_stops_at_quota_never_pays(self):
        g = BudgetGuard(LocalStubModel(), token_budget=200)
        out = g.complete("hello world", max_tokens=50)
        self.assertTrue(out)
        with self.assertRaises(QuotaExhausted):
            g.complete("x" * 4000, max_tokens=500)
        self.assertLessEqual(g.used, 200)

    def test_agent_summarize_degrades_on_quota(self):
        m = SharedMemory()
        a = Agent("a", m, BudgetGuard(LocalStubModel(), token_budget=10))
        a.remember("deadline", "jan 18", source="rules", confidence=0.9)
        text = a.summarize("deadline")
        self.assertIn("stopped", text)
        self.assertIn("jan 18", text)


if __name__ == "__main__":
    unittest.main()
