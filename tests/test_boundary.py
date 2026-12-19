import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared_memory import MekoClient, SharedMemory


class TestQueueResolveStale(unittest.TestCase):
    def test_keep_returns_current_after_earlier_resolve(self):
        m = SharedMemory("queue")
        m.write("k", "v1", agent="a", source="s")
        m.write("k", "v2", agent="b", source="s")
        m.write("k", "v3", agent="c", source="s")
        self.assertEqual(m.resolve("k", accept_incoming=True).value, "v2")
        kept = m.resolve("k", accept_incoming=False)
        self.assertEqual(kept.value, "v2")  # not the stale v1
        self.assertEqual(m.get("k").value, "v2")
        # Regression (2026-12-19 recheck4): generator tags were exhausted
        # by validation and silently stored as ().
        e = SharedMemory().write("g", "v", agent="a", source="s",
                                 tags=(t for t in ["x", "y"]))
        self.assertEqual(e.tags, ("x", "y"))
        with self.assertRaises(ValueError):
            SharedMemory().write("g", "v", agent="a", source="s", tags=5)
        # Tie confidence: newer write wins (mine M1 pin).
        tm = SharedMemory()
        tm.write("k", "old", agent="a", source="s", confidence=0.5)
        tm.write("k", "new", agent="b", source="s", confidence=0.5)
        self.assertEqual(tm.get("k").value, "new")

    def test_second_accept_rebases_version_chain(self):
        m = SharedMemory("queue")
        for v in ("v1", "v2", "v3"):
            m.write("k", v, agent="a", source="s")
        m.resolve("k", accept_incoming=True)
        e = m.resolve("k", accept_incoming=True)
        self.assertEqual((e.version, e.supersedes), (3, 2))
        self.assertEqual([x.version for x in m.provenance("k")], [1, 2, 3])


class TestCjkSearch(unittest.TestCase):
    def test_chinese_substring_query_matches(self):
        m = SharedMemory()
        m.write("deadline", "截止日期一月十八日", agent="a", source="官方规则",
                tags=("期限",))
        self.assertEqual(m.search("截止")[0].key, "deadline")
        self.assertEqual(m.search("期限")[0].key, "deadline")
        self.assertEqual(m.search("不存在的词组xyz"), [])

    def test_search_bad_limit_and_query(self):
        m = SharedMemory()
        m.write("k", "v", agent="a", source="s")
        self.assertEqual(m.search("k", limit=0), [])
        self.assertEqual(m.search("k", limit=-1), [])
        self.assertEqual(m.search("k", limit=1.5), [])
        with self.assertRaises(ValueError):
            m.search(None)


class TestMekoBoundary(unittest.TestCase):
    def _client(self, payload, status=200):
        calls = []

        def transport(method, url, headers, body, timeout):
            calls.append((method, url, body))
            return status, json.dumps(payload).encode()

        return MekoClient(api_key="test", transport=transport), calls

    def test_ensure_skips_non_dict_items(self):
        client, calls = self._client({"data": {"items": ["oops", 42, None]}})
        # list returns junk items; create call gets same payload back
        pack = client.ensure_datapack("ctx-pack")
        self.assertEqual(len(calls), 2)  # fell through to create
        self.assertIsInstance(pack, dict)

    def test_list_limit_clamped_to_official_range(self):
        client, calls = self._client({"data": {"items": []}})
        client.list_datapacks(limit=99999)
        self.assertTrue(calls[0][1].endswith("limit=1000"))
        client.list_datapacks(limit=0)
        self.assertTrue(calls[1][1].endswith("limit=1"))
        with self.assertRaises(ValueError):
            client.list_datapacks(limit="100")

    def test_create_datapack_name_validation(self):
        client, _ = self._client({"data": {}})
        for bad in ("x", "a" * 61, "<script>", "", None):
            with self.assertRaises(ValueError):
                client.create_datapack(bad)


if __name__ == "__main__":
    unittest.main()
