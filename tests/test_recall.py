"""Cross-agent semantic recall: write-through facts read back by a
fresh agent (empty local store) via Meko memory_search, ingested
through the local merge with provenance intact."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared_memory import (Agent, MekoBackedMemory, MekoClient,
                           MekoQuotaError, SharedMemory)

SYNCED = ("contextcon:submission_cutoff:v1:e1\n"
          "submission_cutoff = 2027-01-18 15:59 Beijing "
          "(agent=researcher, source=official rules page, "
          "confidence=0.95, v1, supersedes=eNone, op=write)")


class FakeMCP:
    available = True

    def __init__(self, results=None, error=None):
        self.results = results if results is not None else [
            {"id": "m1", "memory": SYNCED, "score": 0.61}]
        self.error = error
        self.searches = []

    def memory_search(self, query, agent_id="contextcon", limit=5):
        self.searches.append((query, agent_id, limit))
        if self.error:
            raise self.error
        return {"results": self.results}

    def memory_add(self, text, agent_id="contextcon"):
        return {"results": [{"id": "m2"}]}


def backed(mem=None, mcp=None):
    return MekoBackedMemory(mem or SharedMemory(),
                            MekoClient(api_key=""),
                            mcp_client=mcp or FakeMCP())


class TestCrossAgentRecall(unittest.TestCase):
    def test_fresh_agent_recalls_by_synonym_with_provenance(self):
        # "when must we hand it in" shares no token with the fact:
        # local token search alone finds nothing (the 8.3% gap).
        b = backed()
        self.assertEqual(b.memory.search("when must we hand it in"), [])
        reviewer = Agent("reviewer", b)
        facts = reviewer.recall("when must we hand it in")
        self.assertEqual(len(facts), 1)
        self.assertIn("2027-01-18 15:59 Beijing", facts[0])
        self.assertIn("by researcher", facts[0])
        self.assertIn("official rules page", facts[0])
        self.assertEqual(b.last_recall["ingested"], 1)
        # Ingested into the local store: now plain local search hits.
        self.assertEqual(b.memory.get("submission_cutoff").agent,
                         "researcher")

    def test_repeat_recall_does_not_inflate_corroboration(self):
        b = backed()
        b.search("cutoff", agent_id="reviewer")
        audit_len = len(b.memory.audit_log())
        b.search("cutoff", agent_id="reviewer")
        self.assertEqual(len(b.memory.audit_log()), audit_len)
        self.assertEqual(b.last_recall["ingested"], 0)

    def test_unparsed_semantic_hit_never_becomes_fact(self):
        mcp = FakeMCP(results=[
            {"id": "x", "memory": "some free-form memory, no provenance",
             "score": 0.9},
            {"id": "m1", "memory": SYNCED, "score": 0.61}])
        b = backed(mcp=mcp)
        entries = b.search("cutoff")
        self.assertEqual([e.key for e in entries], ["submission_cutoff"])
        self.assertEqual(b.last_recall["skipped_unparsed"], 1)

    def test_remote_recall_does_not_overwrite_stronger_local(self):
        mem = SharedMemory()
        mem.write("submission_cutoff", "2027-01-20 (local official)",
                  agent="planner", source="official rules page",
                  confidence=0.99)
        b = backed(mem)
        entries = b.search("cutoff")
        self.assertEqual(entries[0].value, "2027-01-20 (local official)")
        ops = [a["op"] for a in mem.audit_log()]
        self.assertIn("conflict_rejected", ops)  # rejection on record

    def test_quota_and_failure_degrade_to_local(self):
        for err, degraded in ((MekoQuotaError("402"), "quota_402"),
                              (RuntimeError("down"), "search_failed")):
            mem = SharedMemory()
            mem.write("plan", "ship it", agent="a", source="s",
                      confidence=0.8)
            b = backed(mem, FakeMCP(error=err))
            entries = b.search("plan")
            self.assertEqual([e.key for e in entries], ["plan"])
            self.assertEqual(b.last_recall["degraded"], degraded)

    def test_no_mcp_is_local_only_and_honest(self):
        b = MekoBackedMemory(SharedMemory(), MekoClient(api_key=""))
        self.assertEqual(b.search("anything"), [])
        self.assertEqual(b.last_recall["degraded"], "no_mcp")


if __name__ == "__main__":
    unittest.main()
