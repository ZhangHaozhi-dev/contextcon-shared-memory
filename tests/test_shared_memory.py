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


class TestBoundary(unittest.TestCase):
    def test_provenance_fields_mandatory(self):
        m = SharedMemory()
        for kw in (dict(key=" ", value="v", agent="a", source="s"),
                   dict(key="k", value=" ", agent="a", source="s"),
                   dict(key="k", value="v", agent="", source="s"),
                   dict(key="k", value="v", agent="a", source=" "),
                   dict(key="k", value="v", agent="a", source="s",
                        confidence=True),
                   dict(key="k", value="v", agent="a", source="s",
                        tags="deadline")):
            with self.assertRaises(ValueError):
                m.write(**kw)

    def test_chinese_searchable_and_limit_guard(self):
        m = SharedMemory()
        m.write("截止日期", "一月十八日", agent="a", source="官方")
        self.assertEqual([e.key for e in m.search("截止日期")], ["截止日期"])
        self.assertEqual(m.search("截止日期", limit=0), [])
        self.assertEqual(m.search("截止日期", limit=-1), [])

    def test_queue_resolve_keeps_record_and_versions(self):
        m = SharedMemory("queue")
        m.write("k", "v1", agent="a", source="s")
        m.write("k", "v2", agent="b", source="s")
        m.write("k", "v3", agent="c", source="s")
        m.resolve("k", accept_incoming=True)
        m.resolve("k", accept_incoming=True)
        self.assertEqual(m.get("k").value, "v3")
        self.assertEqual([e.version for e in m.provenance("k")], [1, 2, 3])
        self.assertEqual([c.resolution for c in m.conflicts()],
                         ["resolved_accepted", "resolved_accepted"])
        with self.assertRaises(KeyError):
            m.resolve("k", accept_incoming=True)

    def test_corroboration_audit_carries_source(self):
        m = SharedMemory()
        m.write("k", "v", agent="a", source="s1", confidence=0.5)
        m.write("k", "v", agent="b", source="s2", confidence=0.99)
        corr = [a for a in m.audit_log() if a["op"] == "corroborate"][0]
        self.assertEqual(corr["source"], "s2")
        self.assertEqual(corr["confidence"], 0.99)

    def test_budget_guard_rejects_bad_max_tokens(self):
        g = BudgetGuard(LocalStubModel(), token_budget=100)
        with self.assertRaises(ValueError):
            g.complete("hi", max_tokens=-5)
        with self.assertRaises(ValueError):
            LocalStubModel().complete("hi", max_tokens=0)
        # Non-str prompt: ValueError (not TypeError from len()), no charge.
        for bad in (123, None, b"hi"):
            with self.assertRaises(ValueError):
                g.complete(bad)
        self.assertEqual(g.used, 0)
        # Returned audit/conflict records are copies: tampering with
        # them must not rewrite history or resurrect a resolved queue.
        m = SharedMemory("queue")
        m.write("k", "v1", agent="a", source="s")
        m.write("k", "v2", agent="b", source="s")
        m.resolve("k", accept_incoming=True)
        m.audit_log()[0]["op"] = "tampered"
        m.conflicts()[0].resolution = "queued"
        self.assertEqual(m.audit_log()[0]["op"], "write")
        self.assertEqual(m.conflicts()[0].resolution, "resolved_accepted")
        with self.assertRaises(KeyError):
            m.resolve("k", accept_incoming=True)


if __name__ == "__main__":
    unittest.main()
