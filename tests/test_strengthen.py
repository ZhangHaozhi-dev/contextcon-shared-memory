"""Write-through sync + decision-trace tests (offline fake MCP)."""
import unittest

from shared_memory import SharedMemory
from shared_memory.meko import MekoBackedMemory, MekoQuotaError


class FakeMCP:
    available = True
    def __init__(self, fail_first=0, quota=False):
        self.calls = []
        self.fail_first = fail_first
        self.quota = quota
    def memory_add(self, text, agent_id="contextcon"):
        if self.quota:
            raise MekoQuotaError("free-tier ceiling (402)")
        if self.fail_first > 0:
            self.fail_first -= 1
            raise RuntimeError("network down")
        self.calls.append((text, agent_id))
        return {"id": f"m{len(self.calls)}"}


def backed(fake, strategy="confidence"):
    return MekoBackedMemory(SharedMemory(merge_strategy=strategy),
                            mcp_client=fake)


class TestWriteThrough(unittest.TestCase):
    def test_first_write_synced_with_idempotency_and_provenance(self):
        fake = FakeMCP(); mem = backed(fake)
        entry, status = mem.write("deadline", "2027-01-18", agent="researcher",
                                  source="official", confidence=0.95)
        self.assertEqual(status, "synced")
        text, agent_id = fake.calls[0]
        self.assertIn(f"contextcon:deadline:v1:e{entry.id}", text)
        self.assertIn("agent=researcher", text)
        self.assertIn("source=official", text)
        self.assertIn("confidence=0.95", text)
        self.assertEqual(agent_id, "researcher")

    def test_rejected_write_never_synced_as_fact(self):
        fake = FakeMCP(); mem = backed(fake)
        mem.write("deadline", "2027-01-18", agent="r", source="official",
                  confidence=0.95)
        entry, status = mem.write("deadline", "2027-01-19", agent="p",
                                  source="tweet", confidence=0.4)
        self.assertEqual(status, "skipped_rejected")
        self.assertEqual(entry.value, "2027-01-18")
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("2027-01-19", fake.calls[0][0])

    def test_corroborate_syncs_witness_without_changing_value(self):
        fake = FakeMCP(); mem = backed(fake)
        mem.write("k", "v", agent="a", source="s1", confidence=0.8)
        entry, status = mem.write("k", "v", agent="b", source="s2",
                                  confidence=0.9)
        self.assertEqual((entry.value, status), ("v", "synced"))
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("corroborate:b", fake.calls[1][0])

    def test_queue_not_synced_until_resolve_accept(self):
        fake = FakeMCP(); mem = backed(fake, strategy="queue")
        mem.write("k", "v1", agent="a", source="s", confidence=0.8)
        _, status = mem.write("k", "v2", agent="b", source="s",
                              confidence=0.9)
        self.assertEqual(status, "skipped_rejected")
        self.assertEqual(len(fake.calls), 1)
        entry, status = mem.resolve("k", accept_incoming=True)
        self.assertEqual((entry.value, status), ("v2", "synced"))
        self.assertIn("op=resolve_accept", fake.calls[1][0])

    def test_failure_queues_local_write_survives_flush_no_dup(self):
        fake = FakeMCP(fail_first=1); mem = backed(fake)
        entry, status = mem.write("k", "v", agent="a", source="s",
                                  confidence=0.8)
        self.assertEqual(status, "queued_local")
        self.assertEqual(mem.memory.get("k").value, "v")
        self.assertEqual(mem.flush_pending(), {"sent": 1, "pending": 0})
        self.assertEqual(mem.flush_pending(), {"sent": 0, "pending": 0})
        self.assertEqual(len(fake.calls), 1)

    def test_pending_flush_same_key_version_ascending(self):
        fake = FakeMCP(fail_first=99); mem = backed(fake, strategy="latest")
        mem.write("k", "v1", agent="a", source="s", confidence=0.8)
        mem.write("k", "v2", agent="a", source="s", confidence=0.8)
        fake.fail_first = 0
        self.assertEqual(mem.flush_pending()["sent"], 2)
        self.assertIn(":v1:", fake.calls[0][0])
        self.assertIn(":v2:", fake.calls[1][0])

    def test_no_mcp_local_stub_zero_network(self):
        mem = MekoBackedMemory(SharedMemory())
        entry, status = mem.write("k", "v", agent="a", source="s")
        self.assertEqual((entry.value, status), ("v", "local_stub"))

    def test_quota_402_stops_and_queues_never_pays(self):
        fake = FakeMCP(quota=True); mem = backed(fake)
        _, status = mem.write("k", "v", agent="a", source="s")
        self.assertEqual(status, "queued_local")
        self.assertEqual(mem.mode, "local-stub")
        _, status2 = mem.write("k2", "v2", agent="a", source="s")
        self.assertEqual(status2, "queued_local")
        self.assertEqual(fake.calls, [])

    def test_sync_text_carries_no_credential(self):
        fake = FakeMCP(); mem = backed(fake)
        mem.write("k", "plain value", agent="a", source="s")
        text = fake.calls[0][0]
        self.assertNotIn("Bearer", text)
        self.assertNotIn("api_key", text.lower())


class TestDecisionTrace(unittest.TestCase):
    def test_trace_answers_why_with_real_ts(self):
        fake = FakeMCP(); mem = backed(fake)
        mem.write("deadline", "2027-01-18", agent="researcher",
                  source="official", confidence=0.95)
        mem.write("deadline", "2027-01-19", agent="planner",
                  source="tweet", confidence=0.4)
        trace = mem.decision_trace("deadline")
        self.assertEqual(len(trace), 2)
        first, rejected = trace
        self.assertEqual(first["sync_status"], "synced")
        self.assertIsInstance(first["ts"], float)
        self.assertEqual(rejected["op"], "conflict_rejected")
        self.assertEqual(rejected["value_after"], "2027-01-18")
        self.assertEqual(rejected["resolution"], "kept_existing")
        self.assertIn("0.4 < 0.95", rejected["reason"])
        self.assertEqual(rejected["actor"]["agent"], "planner")
        self.assertEqual(rejected["incumbent"]["value"], "2027-01-18")
        self.assertEqual(rejected["challenger"]["value"], "2027-01-19")
        self.assertEqual(rejected["sync_status"], "skipped_rejected")
        self.assertTrue(rejected["idempotency_key"].startswith(
            "contextcon:deadline:v2:e"))

    def test_trace_key_filter_and_validation(self):
        mem = SharedMemory()
        mem.write("a", "1", agent="x", source="s")
        mem.write("b", "2", agent="x", source="s")
        self.assertEqual(len(mem.decision_trace()), 2)
        self.assertEqual(len(mem.decision_trace("a")), 1)
        with self.assertRaises(ValueError):
            mem.decision_trace(123)


if __name__ == "__main__":
    unittest.main()
