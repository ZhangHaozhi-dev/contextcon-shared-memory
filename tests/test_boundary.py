import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared_memory import (Agent, BudgetGuard, MekoBackedMemory,
                           MekoClient, MekoError, MekoMCPClient,
                           MekoQuotaError, SharedMemory,
                           load_api_key)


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
        # Regression (2026-12-21 build2): returned entries were live
        # objects -- mutating one rewrote stored facts with no audit.
        lm = SharedMemory()
        e = lm.write("k", "v1", agent="a", source="s", confidence=0.9)
        e.value, e.confidence = "HACKED", 0.0
        lm.get("k").value = "HACKED"
        lm.search("k")[0].value = "HACKED"
        lm.provenance("k")[0].value = "HACKED"
        self.assertEqual(lm.snapshot(), {"k": "v1"})
        self.assertEqual(lm.get("k").confidence, 0.9)
        qm = SharedMemory("queue")
        qm.write("k", "v1", agent="a", source="s")
        qm.write("k", "v2", agent="b", source="s")
        qm.conflicts()[0].incoming.value = "HACKED"
        self.assertEqual(qm.resolve("k", accept_incoming=True).value, "v2")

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
        # Regression (2026-12-21 build2): server-controlled error/pack
        # payloads of the wrong shape crashed with AttributeError.
        c500, _ = self._client({"error": "oops"}, status=500)
        with self.assertRaises(MekoError):
            c500.list_datapacks()
        c402, _ = self._client({"error": "oops"}, status=402)
        with self.assertRaises(MekoQuotaError):
            c402.list_datapacks()
        seq = [(200, {"data": {"items": []}}), (200, {"data": ["x"]})]
        backed = MekoBackedMemory(SharedMemory(), MekoClient(
            api_key="t",
            transport=lambda *a: (seq[0][0],
                                  json.dumps(seq.pop(0)[1]).encode())))
        self.assertEqual(backed.connect(), "local-stub")  # not "meko"
        bad_info = MekoBackedMemory(SharedMemory(), MekoClient(
            api_key="t",
            transport=lambda *a: (200, json.dumps({"data": [1]}).encode())))
        bad_info.mode, bad_info.datapack_id = "meko", "p1"
        self.assertEqual(bad_info.status()["mode"], "local-stub")
        # Regression (2026-12-22 pipeline12): promote_memories split a
        # bare-string id list into per-character ids; None ids became
        # the literal path segment "None".
        for bad_ids in ("abc", None, [1], [""]):
            with self.assertRaises(ValueError):
                client.promote_memories("pack1", bad_ids)
        with self.assertRaises(ValueError):
            client.describe_datapack(None)
        with self.assertRaises(ValueError):
            client.create_datapack("valid-name", 123)
        # Truthy non-bool must not silently accept a queued conflict.
        qm = SharedMemory("queue")
        qm.write("k", "v1", agent="a", source="s")
        qm.write("k", "v2", agent="b", source="s")
        with self.assertRaises(ValueError):
            qm.resolve("k", accept_incoming="no")
        with self.assertRaises(ValueError):
            qm.get(["k"])
        # Regression (2026-12-22 pipeline577 round2): invalid
        # datapack_name crashed connect() instead of degrading;
        # non-str key crashed the redaction paths; whitespace key
        # counted as a credential; empty promote silently POSTed;
        # non-object MCP body pretended success; provenance()
        # silently returned [] for a non-str key.
        empty, _ = self._client({"data": {"items": []}})
        for bad_name in ("x", None):
            backed = MekoBackedMemory(SharedMemory(), empty,
                                      datapack_name=bad_name)
            self.assertEqual(backed.connect(), "local-stub")
        for cls in (MekoClient, MekoMCPClient):
            with self.assertRaises(ValueError):
                cls(api_key=123)
            self.assertFalse(cls(api_key="   ").available)
        with self.assertRaises(ValueError):
            client.promote_memories("pack1", [])
        for raw in (b'[{"result":{}}]', b'"hello"', b"42"):
            mcp = MekoMCPClient(
                api_key="t",
                transport=lambda *a, raw=raw: (200, raw))
            with self.assertRaises(MekoError):
                mcp.list_tools()
        # (long key: a 1-char key redacts every "t" in the body,
        # corrupting "result" itself -- round4 envelope check then
        # correctly reports MALFORMED instead of fake success)
        mcp = MekoMCPClient(
            api_key="test",
            transport=lambda *a: (200, json.dumps(
                {"result": {"serverInfo": "x"}}).encode()))
        self.assertEqual(mcp.connect(), {})
        with self.assertRaises(ValueError):
            qm.provenance(["k"])
        # Regression (2026-12-22 build1 round3): a non-str datapack id
        # faked mode="meko" in connect() then crashed status(); a
        # malformed transport return escaped connect() as TypeError;
        # an empty MCP body pretended success; a dict conversation id
        # was str()-ed into a bogus id; a padded ensure name created
        # a duplicate pack; bad ctor params crashed AttributeError.
        for bad_id in ({"x": 1}, ["a"], "  "):
            backed = MekoBackedMemory(SharedMemory(), MekoClient(
                api_key="t", transport=lambda *a, i=bad_id: (
                    200, json.dumps({"data": {"items": [
                        {"name": "contextcon-shared-memory",
                         "id": i}]}}).encode())))
            self.assertEqual(backed.connect(), "local-stub")
            self.assertEqual(backed.status()["mode"], "local-stub")
        int_id = MekoBackedMemory(SharedMemory(), MekoClient(
            api_key="t", transport=lambda *a: (
                200, json.dumps({"data": {"items": [
                    {"name": "contextcon-shared-memory",
                     "id": 123}]}}).encode())))
        self.assertEqual(int_id.connect(), "meko")
        self.assertEqual(int_id.datapack_id, "123")
        for bad_ret in ((200,), ("200", b"{}"), None, "junk"):
            backed = MekoBackedMemory(SharedMemory(), MekoClient(
                api_key="t", transport=lambda *a, r=bad_ret: r))
            self.assertEqual(backed.connect(), "local-stub")
            mcp = MekoMCPClient(api_key="t",
                                transport=lambda *a, r=bad_ret: r)
            with self.assertRaises(MekoError):
                mcp.connect()
        for raw in (b"", b"not json", None):
            mcp = MekoMCPClient(api_key="t",
                                transport=lambda *a, r=raw: (200, r))
            with self.assertRaises(MekoError):
                mcp.connect()
        mcp = MekoMCPClient(api_key="t", transport=lambda *a: (
            200, json.dumps({"result": {"structuredContent": {
                "conversation_id": {"x": 1}}}}).encode()))
        with self.assertRaises(MekoError):
            mcp.ensure_conversation()
        with self.assertRaises(ValueError):
            mcp.memory_add("hi", agent_id=123)
        padded, calls = self._client(
            {"data": {"items": [{"name": "foo", "id": "old"}]}})
        self.assertEqual(padded.ensure_datapack("  foo  ")["id"], "old")
        self.assertEqual(len(calls), 1)  # matched, no duplicate create
        with self.assertRaises(ValueError):
            padded.ensure_datapack("x")
        with self.assertRaises(ValueError):
            padded.ensure_datapack("foo", 123)
        for cls in (MekoClient, MekoMCPClient):
            with self.assertRaises(ValueError):
                cls(api_key="t", timeout="x")
            with self.assertRaises(ValueError):
                cls(api_key="t", timeout=-1)
            with self.assertRaises(ValueError):
                cls(api_key="t", transport=123)
        with self.assertRaises(ValueError):
            MekoClient(api_key="t", base_url=123)
        with self.assertRaises(ValueError):
            MekoMCPClient(api_key="t", url="")
        with self.assertRaises(ValueError):
            BudgetGuard(None, 100)
        with self.assertRaises(ValueError):
            Agent("a", None)
        with self.assertRaises(ValueError):
            Agent(123, SharedMemory())
        with self.assertRaises(ValueError):
            MekoBackedMemory(None, MekoClient(api_key=""))
        # Regression (2026-12-22 round4): MCP envelope without result
        # (notification) or with a wrong id faked success; a trailing
        # SSE notification overwrote the real response; non-object
        # tool results violated the -> dict contract.
        for raw in (b'{"jsonrpc":"2.0","id":1,'
                    b'"method":"notifications/progress"}',
                    b'{"jsonrpc":"2.0","id":999,"result":'
                    b'{"serverInfo":{"name":"x"}}}'):
            mcp = MekoMCPClient(api_key="test",
                                transport=lambda *a, r=raw: (200, r))
            with self.assertRaises(MekoError):
                mcp.connect()
        mcp = MekoMCPClient(api_key="test", transport=lambda *a: (
            200, b'data: {"jsonrpc":"2.0","id":1,"result":'
                 b'{"serverInfo":{"name":"x"}}}\n\n'
                 b'data: {"jsonrpc":"2.0",'
                 b'"method":"notifications/progress"}\n'))
        self.assertEqual(mcp.connect(), {"name": "x"})
        for structured in ([1, 2], "hello", 42):
            mcp = MekoMCPClient(api_key="test",
                                transport=lambda *a, v=structured: (
                                    200, json.dumps({"result": {
                                        "structuredContent": v}}).encode()))
            mcp.conversation_id = "c1"
            with self.assertRaises(MekoError):
                mcp.memory_add("hi")
        # Non-final HTTP status (0/-1/302) faked a Meko connection;
        # a transport raising http.client errors (not OSError) or a
        # client without available() crashed connect() outright.
        for bad_status in (-1, 0, 302):
            backed = MekoBackedMemory(SharedMemory(), MekoClient(
                api_key="test",
                transport=lambda *a, v=bad_status: (v, json.dumps(
                    {"data": {"items": [{
                        "name": "contextcon-shared-memory",
                        "id": "p1"}]}}).encode())))
            self.assertEqual(backed.connect(), "local-stub")

        def _boom(*a):
            raise RuntimeError("transport exploded")
        backed = MekoBackedMemory(SharedMemory(), MekoClient(
            api_key="test", transport=_boom))
        self.assertEqual(backed.connect(), "local-stub")

        class _Bare:
            def ensure_datapack(self, name, description=""):
                return {"id": "p"}
            def describe_datapack(self, datapack_id):
                return {}
        backed = MekoBackedMemory(SharedMemory(), _Bare())
        self.assertEqual(backed.connect(), "local-stub")
        # Padded ids were sent verbatim (%20%20p1%20%20 / " p1 ");
        # ensure_datapack only scanned the first 100 packs.
        padded, calls = self._client({"data": {"items": []}})
        padded.describe_datapack("  p1  ")
        self.assertTrue(calls[-1][1].endswith("/datapacks/p1"))
        padded.promote_memories(" p1 ", [" m1 "])
        self.assertEqual(json.loads(calls[-1][2]),
                         {"datapack_id": "p1", "memory_ids": ["m1"]})
        padded.ensure_datapack("foo-pack")
        self.assertIn("limit=1000", calls[-1][1] if "limit=" in
                      calls[-1][1] else calls[-2][1])
        # A key with internal whitespace/newline is not a credential.
        with self.assertRaises(ValueError):
            MekoClient(api_key="a b")
        # Non-str model output violated -> str and was returned as-is.
        class _BadModel:
            def complete(self, prompt, *, max_tokens=128):
                return 123
        guard = BudgetGuard(_BadModel(), 1000)
        with self.assertRaises(ValueError):
            guard.complete("hi")
        self.assertGreater(guard.used, 0)  # call happened, charged
        with self.assertRaises(ValueError):
            Agent("a", SharedMemory(), _BadModel()).summarize("q")
        # resolve() non-str key raised KeyError, unlike get/provenance;
        # Korean substring queries never matched (no Hangul bigrams).
        with self.assertRaises(ValueError):
            qm.resolve(["k"], accept_incoming=True)
        km = SharedMemory()
        km.write("deadline", "마감일 일월십팔일", agent="a", source="s")
        self.assertEqual(km.search("마감")[0].key, "deadline")

        # Regression (2026-12-22 pipeline586 build): a 200 with a
        # garbage/scalar body faked REST success ({} / 123) and made
        # ensure_datapack duplicate-create; empty MCP tool results
        # and a missing tools list faked success; a preset junk
        # conversation_id was sent verbatim; URLs were unvalidated
        # (newline/ftp/userinfo); a BOM corrupted the loaded key and
        # a str secret path crashed; padded keys split provenance;
        # a model raising mid-call was not charged to the budget.
        for raw in (b"<html>oops", b"null", b"123", b'"ok"'):
            bad = MekoClient(api_key="test"+"key123",
                             transport=lambda *a, r=raw: (200, r))
            with self.assertRaises(MekoError):
                bad.health()
        calls = []
        def _garbage(method, url, headers, body, timeout):
            calls.append(method)
            return 200, b"garbage"
        with self.assertRaises(MekoError):
            MekoClient(api_key="test"+"key123",
                       transport=_garbage).ensure_datapack("my-pack")
        self.assertEqual(calls, ["GET"])  # no duplicate-create POST
        big = MekoClient(api_key="test"+"key123", transport=lambda *a: (
            500, json.dumps({"error": {"code": "X" * 5000,
                                       "message": "Y" * 5000}}).encode()))
        with self.assertRaises(MekoError) as ctx:
            big.list_datapacks()
        self.assertLess(len(str(ctx.exception)), 500)
        for payload in ({"tools": "nope"}, {}):
            mcp = MekoMCPClient(api_key="test"+"key123", transport=lambda *a, v=payload: (
                200, json.dumps({"id": 1, "result": v}).encode()))
            with self.assertRaises(MekoError):
                mcp.list_tools()
        seq = [{"structuredContent": {"conversation_id": "c1"}},
               {"content": []}]
        mcp = MekoMCPClient(api_key="test"+"key123", transport=lambda *a: (
            200, json.dumps({"id": 1, "result": seq.pop(0)}).encode()))
        with self.assertRaises(MekoError):
            mcp.memory_add("hi")
        mcp = MekoMCPClient(api_key="test"+"key123", transport=lambda *a: (
            200, json.dumps({"id": 1, "result": {
                "structuredContent": {"conversation_id": "c9"}}}).encode()))
        mcp.conversation_id = {"x": 1}
        self.assertEqual(mcp.ensure_conversation(), "c9")
        for bad_url in ("https://x.example\nInject: 1", "ftp://x",
                        "https://user:pass@x.example", "not a url"):
            with self.assertRaises(ValueError):
                MekoClient(api_key="test"+"key123", base_url=bad_url)
        import os, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "k"
            key_file.write_bytes(b"\xef\xbb\xbf" + b"testkey123\n")
            saved = os.environ.pop("MEKO_API_KEY", None)
            try:
                self.assertEqual(load_api_key(str(key_file)), "test"+"key123")
            finally:
                if saved is not None:
                    os.environ["MEKO_API_KEY"] = saved
        with self.assertRaises(ValueError):
            load_api_key(123)
        pm = SharedMemory()
        pm.write(" deadline ", "v1", agent=" a ", source=" s ",
                 tags=("", " x ", "x"))
        self.assertEqual(pm.snapshot(), {"deadline": "v1"})
        self.assertEqual(pm.get("deadline").tags, ("x",))
        self.assertEqual(pm.provenance(" deadline ")[0].agent, "a")
        class _Boom:
            def complete(self, prompt, *, max_tokens=128):
                raise RuntimeError("billed then failed")
        guard = BudgetGuard(_Boom(), 10000)
        with self.assertRaises(RuntimeError):
            guard.complete("hi")
        self.assertGreater(guard.used, 0)
        manual = MekoBackedMemory(SharedMemory(),
                                  MekoClient(api_key=""))
        manual.mode = "meko"
        self.assertEqual(manual.status()["mode"], "local-stub")

        # 2026-12-25 queue round: whitespace value corroborates (no
        # false conflict); higher-confidence witness raises stored
        # confidence so a mid-confidence write cannot overwrite it;
        # witness tags merge; dict tags rejected; BudgetGuard caps
        # output at the max_tokens it charged for.
        cm = SharedMemory()
        cm.write("k", "hello", agent="a", source="s", confidence=0.5)
        cm.write("k", " hello ", agent="b", source="official",
                 confidence=0.99, tags=("verified",))
        self.assertEqual(cm.conflicts(), [])
        self.assertEqual(cm.get("k").confidence, 0.99)
        self.assertEqual(cm.get("k").tags, ("verified",))
        self.assertEqual(cm.write("k", "other", agent="c", source="s",
                                  confidence=0.6).value, "hello")
        with self.assertRaises(ValueError):
            cm.write("k2", "v", agent="a", source="s", tags={"x": 1})
        class _Big:
            def complete(self, prompt, *, max_tokens=128):
                return "y" * 100000
        capped = BudgetGuard(_Big(), 10000).complete("hi", max_tokens=10)
        self.assertEqual(len(capped), 40)

if __name__ == "__main__":
    unittest.main()
