import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared_memory import (MekoBackedMemory, MekoClient, MekoError,
                           MekoQuotaError, MekoUnavailable, SharedMemory,
                           load_api_key)

FAKE_KEY = "mko_tkn_testkey_not_real"


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers, body))
        status, payload = self.responses.pop(0)
        return status, json.dumps(payload).encode()


class TestKeyLoading(unittest.TestCase):
    def test_missing_key_file_returns_none(self):
        self.assertIsNone(load_api_key(Path("/nonexistent/meko_api_key")))

    def test_no_key_client_unavailable_and_degrades(self):
        client = MekoClient(api_key="")
        self.assertFalse(client.available)
        with self.assertRaises(MekoUnavailable):
            client.list_datapacks()
        backed = MekoBackedMemory(SharedMemory(), client)
        self.assertEqual(backed.connect(), "local-stub")
        self.assertEqual(backed.status()["mode"], "local-stub")


class TestRequests(unittest.TestCase):
    def test_auth_and_user_agent_headers(self):
        t = FakeTransport([(200, {"data": {"items": []}})])
        MekoClient(api_key=FAKE_KEY, transport=t).list_datapacks()
        method, url, headers, _ = t.calls[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/datapacks?limit=100"))
        self.assertEqual(headers["Authorization"], f"Bearer {FAKE_KEY}")
        self.assertIn("User-Agent", headers)

    def test_health_needs_no_key(self):
        t = FakeTransport([(200, {"data": {"status": "ok"}})])
        out = MekoClient(api_key="", transport=t).health()
        self.assertEqual(out["status"], "ok")
        self.assertNotIn("Authorization", t.calls[0][2])

    def test_create_and_ensure_datapack(self):
        t = FakeTransport([
            (200, {"data": {"items": []}}),
            (201, {"data": {"datapack_id": "dp-1", "name": "ctx"}}),
        ])
        pack = MekoClient(api_key=FAKE_KEY, transport=t).ensure_datapack("ctx")
        self.assertEqual(pack["datapack_id"], "dp-1")
        body = json.loads(t.calls[1][3])
        self.assertEqual(body["name"], "ctx")

    def test_ensure_reuses_existing(self):
        t = FakeTransport([(200, {"data": {"items": [
            {"datapack_id": "dp-9", "datapack_name": "ctx"}]}})])
        pack = MekoClient(api_key=FAKE_KEY, transport=t).ensure_datapack("ctx")
        self.assertEqual(pack["datapack_id"], "dp-9")
        self.assertEqual(len(t.calls), 1)  # no create call

    def test_free_tier_402_is_quota_stop(self):
        t = FakeTransport([(402, {"error": {
            "code": "FREE_TIER_DATAPACK_LIMIT", "message": "cap"}})])
        with self.assertRaises(MekoQuotaError):
            MekoClient(api_key=FAKE_KEY, transport=t).create_datapack("ctx")

    def test_error_never_leaks_key(self):
        t = FakeTransport([(401, {"error": {
            "code": "UNAUTHORIZED", "message": "bad key"}})])
        with self.assertRaises(MekoError) as ctx:
            MekoClient(api_key=FAKE_KEY, transport=t).list_datapacks()
        self.assertNotIn(FAKE_KEY, str(ctx.exception))


class TestBackedMemory(unittest.TestCase):
    def test_connect_and_status_via_meko(self):
        t = FakeTransport([
            (200, {"data": {"items": [
                {"datapack_id": "dp-1", "datapack_name": "contextcon-shared-memory"}]}}),
            (200, {"data": {"memory_count": 3, "collective_memory_count": 1}}),
        ])
        mem = SharedMemory()
        mem.write("deadline", "jan 18", agent="a", source="rules", confidence=0.9)
        backed = MekoBackedMemory(mem, MekoClient(api_key=FAKE_KEY, transport=t))
        self.assertEqual(backed.connect(), "meko")
        status = backed.status()
        self.assertEqual(status["datapack_id"], "dp-1")
        self.assertEqual(status["meko_memory_count"], 3)
        self.assertEqual(status["local_keys"], 1)


class TestDegradeAndRedact(unittest.TestCase):
    def test_connect_degrades_on_api_and_network_errors(self):
        t = FakeTransport([(500, {"error": {"code": "E", "message": "boom"}})])
        backed = MekoBackedMemory(SharedMemory(),
                                  MekoClient(api_key=FAKE_KEY, transport=t))
        self.assertEqual(backed.mode, "local-stub")  # key != connected
        self.assertEqual(backed.connect(), "local-stub")

        def down(*args):
            raise OSError("network down")
        backed = MekoBackedMemory(
            SharedMemory(), MekoClient(api_key=FAKE_KEY, transport=down))
        self.assertEqual(backed.connect(), "local-stub")

    def test_datapack_id_is_url_quoted(self):
        t = FakeTransport([(200, {"data": {}})])
        MekoClient(api_key=FAKE_KEY, transport=t).describe_datapack("../health?x=1")
        self.assertTrue(t.calls[0][1].endswith(
            "/datapacks/..%2Fhealth%3Fx%3D1"))

    def test_server_echoed_key_is_redacted(self):
        t = FakeTransport([(401, {"error": {
            "code": "X", "message": f"echo {FAKE_KEY}"}})])
        with self.assertRaises(MekoError) as ctx:
            MekoClient(api_key=FAKE_KEY, transport=t).list_datapacks()
        self.assertNotIn(FAKE_KEY, str(ctx.exception))
        # Regression (2026-12-22 pipeline12): key echoed in the error
        # *code* field (incl. the 402 quota path) leaked unredacted.
        for status in (500, 402):
            t = FakeTransport([(status, {"error": {
                "code": FAKE_KEY, "message": "fail"}})])
            with self.assertRaises(Exception) as ctx:
                MekoClient(api_key=FAKE_KEY, transport=t).list_datapacks()
            self.assertNotIn(FAKE_KEY, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class TestMekoMCPOffline(unittest.TestCase):
    def _fake(self, calls):
        import json as _json
        def transport(method, url, headers, body, timeout):
            payload = _json.loads(body)
            calls.append(payload["method"])
            if payload["method"] == "initialize":
                result = {"serverInfo": {"name": "Meko MCP"}}
            elif payload["method"] == "tools/list":
                result = {"tools": [{"name": "memory_add"},
                                    {"name": "memory_search"}]}
            else:
                name = payload["params"]["name"]
                if name == "conversation_create":
                    result = {"structuredContent": {"conversation_id": "c1"}}
                elif name == "memory_add":
                    result = {"structuredContent": {"results": [{"id": "m1"}]}}
                else:
                    result = {"structuredContent": {"results": [{"id": "m1", "score": 0.9}]}}
            return 200, ("event: message\ndata: " + _json.dumps(
                {"jsonrpc": "2.0", "id": payload["id"], "result": result})).encode()
        return transport

    def test_mcp_flow_offline(self):
        from shared_memory.meko import MekoMCPClient
        calls = []
        c = MekoMCPClient(api_key=FAKE_KEY, transport=self._fake(calls))
        self.assertEqual(c.connect()["name"], "Meko MCP")
        self.assertIn("memory_add", c.list_tools())
        self.assertEqual(c.memory_add("hello")["results"][0]["id"], "m1")
        self.assertEqual(c.memory_search("hello")["results"][0]["score"], 0.9)
        self.assertEqual(c.conversation_id, "c1")
        # Regression (2026-12-22 pipeline12): malformed MCP payloads
        # (bare-string error, non-object result, junk tools/conversation)
        # crashed with AttributeError instead of MekoError/degrade.
        import json as _json
        from shared_memory.meko import MekoError as _ME

        def fixed(payload):
            return lambda *a: (200, _json.dumps(payload).encode())
        with self.assertRaises(_ME):
            MekoMCPClient(api_key=FAKE_KEY,
                          transport=fixed({"error": "boom"})).connect()
        with self.assertRaises(_ME):
            MekoMCPClient(api_key=FAKE_KEY,
                          transport=fixed({"result": [1]})).connect()
        junk = MekoMCPClient(api_key=FAKE_KEY, transport=fixed(
            {"result": {"tools": ["x", {"name": "memory_add"}]}}))
        self.assertEqual(junk.list_tools(), ["memory_add"])
        junk = MekoMCPClient(api_key=FAKE_KEY, transport=fixed(
            {"result": {"structuredContent": {"conversation": "abc"}}}))
        with self.assertRaises(_ME):
            junk.ensure_conversation()

    def test_mcp_no_key_unavailable(self):
        from shared_memory.meko import MekoMCPClient, MekoUnavailable
        c = MekoMCPClient(api_key="")
        with self.assertRaises(MekoUnavailable):
            c.connect()
