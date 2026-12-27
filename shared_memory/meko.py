"""Meko REST adapter (ContextCon: Use of Meko is 30% of judging).

Official Datapack API (https://docs.mekodata.ai/reference/datapack-api/):
base https://api.mekodata.ai/api/v1, `Authorization: Bearer <key>` plus a
mandatory `User-Agent`. Memory add/search live on the MCP server; REST
covers health, datapack CRUD and memory promotion.

Key handling: read from $MEKO_API_KEY or .secrets/meko_api_key (0600).
The key is never printed, logged, or embedded in errors. With no key the
adapter reports unavailable and callers degrade to the local stub --
zero cost, never a paid fallback. Free-tier overage returns HTTP 402;
that surfaces as MekoQuotaError so callers stop instead of paying.
"""
from __future__ import annotations

import json
import math
import re
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = "https://api.mekodata.ai/api/v1"
USER_AGENT = "contextcon-shared-memory/0.1"
_SECRET_FILE = Path(__file__).resolve().parent.parent / ".secrets" / "meko_api_key"


class MekoUnavailable(RuntimeError):
    """No API key configured; degrade to local stub."""


class MekoQuotaError(RuntimeError):
    """Free-tier ceiling hit (HTTP 402). Stop; never upgrade/pay."""


class MekoError(RuntimeError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"Meko API {status} {code}: {message}")
        self.status, self.code = status, code


def _usable_key(key: str) -> str | None:
    """A key with internal whitespace (e.g. a newline pasted into the
    env var / secret file) is not a credential: sending it would put
    a raw newline in the Authorization header. Treat as no key."""
    key = key.strip().lstrip("\ufeff").strip()
    if not key or any(ch.isspace() for ch in key):
        return None
    return key


def load_api_key(secret_file=_SECRET_FILE) -> str | None:
    env = _usable_key(os.environ.get("MEKO_API_KEY", ""))
    if env:
        return env
    if not isinstance(secret_file, (str, Path)):
        raise ValueError("secret_file must be a path")
    try:
        # utf-8-sig: a BOM saved by an editor is not part of the key;
        # sending it would corrupt the Authorization header.
        return _usable_key(Path(secret_file).read_text(
            encoding="utf-8-sig"))
    except OSError:
        return None


def _clean_key(api_key: str | None) -> str | None:
    """Normalise an explicitly passed key. A non-string key would crash
    the redaction paths (str.replace / `in`) exactly when an error is
    being reported; a whitespace-only key is no key, not a credential."""
    if api_key is None:
        return load_api_key()
    if not isinstance(api_key, str):
        raise ValueError("api_key must be a string")
    if api_key.strip() and _usable_key(api_key) is None:
        raise ValueError("api_key must not contain whitespace")
    return _usable_key(api_key)


def _clean_url(url, label: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{label} must be a non-empty string")
    url = url.strip()
    # Whitespace/control inside the URL (e.g. a pasted newline) and
    # non-http(s) schemes are not endpoints; userinfo credentials in
    # the URL would leak into any log/error that prints it.
    parsed = urllib.parse.urlparse(url)
    if any(ch.isspace() or ord(ch) < 0x20 for ch in url) \
            or parsed.scheme not in ("http", "https") \
            or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError(f"{label} must be an http(s) URL without "
                         "whitespace or embedded credentials")
    return url.rstrip("/")


def _clean_timeout(timeout) -> float:
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    return float(timeout)


def _clean_transport(transport):
    if transport is not None and not callable(transport):
        raise ValueError("transport must be callable")
    return transport or _urllib_transport


def _transport_result(result) -> tuple[int, bytes | str]:
    """Validate a transport return. A malformed (status, body) pair
    must surface as an honest MekoError, not crash callers with
    TypeError/ValueError from unpacking or status comparison --
    connect()'s degrade-never-crash contract depends on it."""
    try:
        status, raw = result
    except (TypeError, ValueError):
        raise MekoError(0, "MALFORMED",
                        "transport did not return (status, body)")
    if isinstance(status, bool) or not isinstance(status, int) \
            or not (200 <= status <= 299 or 400 <= status <= 599):
        # 0/-1/1xx/3xx from a transport is not a final HTTP response;
        # treating it as success faked a Meko connection in connect().
        raise MekoError(0, "MALFORMED",
                        "transport status was not a final HTTP status")
    if raw is None:
        raw = b""
    if not isinstance(raw, (bytes, bytearray, str)):
        raise MekoError(0, "MALFORMED", "transport body was not bytes/str")
    return status, raw


def _clean_id(value) -> str | None:
    """Normalise a server-returned id. Ints are plausible ids; a
    dict/list/blank string is not -- str()-ing it would invent a
    bogus id and fake a successful connection."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _urllib_transport(method: str, url: str, headers: dict,
                      body: bytes | None, timeout: float):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class MekoClient:
    """Thin REST client; transport injectable for offline tests."""

    def __init__(self, api_key: str | None = None, *,
                 base_url: str = BASE_URL, transport=None,
                 timeout: float = 15.0) -> None:
        self._key = _clean_key(api_key)
        self.base_url = _clean_url(base_url, "base_url")
        self._transport = _clean_transport(transport)
        self.timeout = _clean_timeout(timeout)

    @property
    def available(self) -> bool:
        return bool(self._key)

    def _request(self, method: str, path: str, payload: dict | None = None,
                 *, auth: bool = True):
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if auth:
            if not self._key:
                raise MekoUnavailable(
                    "no Meko API key configured; using local stub")
            headers["Authorization"] = f"Bearer {self._key}"
        body = None
        if payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        status, raw = _transport_result(self._transport(
            method, self.base_url + path, headers, body, self.timeout))
        try:
            data = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            data = None
        if status < 400 and not isinstance(data, dict):
            # A 200 with an HTML/garbage/scalar body is not success:
            # returning {} faked health/list results and made
            # ensure_datapack fall through to a duplicate create.
            raise MekoError(status, "MALFORMED",
                            "Meko response was not a JSON object")
        if status >= 400:
            # Error payloads are server-controlled: "error" may be a
            # bare string, not a dict -- normalise instead of crashing.
            raw_err = data.get("error", {}) if isinstance(data, dict) else {}
            err = raw_err if isinstance(raw_err, dict) else (
                {"message": str(raw_err)} if raw_err else {})
            # A server echoing the key back must not leak it into logs --
            # in the code field just as much as in the message.
            def _redact(text: str) -> str:
                return (text.replace(self._key, "[redacted]")
                        if self._key else text)
            if status == 402:
                raise MekoQuotaError(
                    f"free-tier ceiling "
                    f"({_redact(str(err.get('code', '402')))[:200]}); "
                    "stopping, not paying")
            # Server-controlled text: cap it like the MCP path, so a
            # huge echo cannot flood logs (redaction runs first).
            message = _redact(str(err.get("message",
                                          "request failed")))[:200]
            raise MekoError(status,
                            _redact(str(err.get("code",
                                                "UNKNOWN")))[:200],
                            message)
        return data.get("data", data) if isinstance(data, dict) else data

    # -- official endpoints ----------------------------------------------
    def health(self):
        """GET /health -- no key required."""
        return self._request("GET", "/health", auth=False)

    def list_datapacks(self, limit: int = 100):
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ValueError("limit must be an int")
        limit = min(1000, max(1, limit))  # official range 1..1000
        return self._request("GET", f"/datapacks?limit={limit}")

    @staticmethod
    def _validate_datapack(name: str, description: str) -> str:
        # Official validation: 3..60 chars, no HTML tag.
        if not isinstance(name, str) or not 3 <= len(name.strip()) <= 60 \
                or "<" in name or ">" in name:
            raise ValueError("datapack name must be 3..60 chars, no HTML")
        if not isinstance(description, str):
            raise ValueError("datapack description must be a string")
        return name.strip()

    def create_datapack(self, name: str, description: str = ""):
        payload: dict = {"name": self._validate_datapack(name, description)}
        if description:
            payload["description"] = description
        return self._request("POST", "/datapacks", payload)

    def describe_datapack(self, datapack_id: str):
        if not isinstance(datapack_id, str) or not datapack_id.strip():
            raise ValueError("datapack_id must be a non-empty string")
        return self._request(
            "GET", "/datapacks/" + urllib.parse.quote(
                datapack_id.strip(), safe=""))

    def promote_memories(self, datapack_id: str, memory_ids: list):
        """POST /promote-memories -- share private memories into the pack."""
        if not isinstance(datapack_id, str) or not datapack_id.strip():
            raise ValueError("datapack_id must be a non-empty string")
        # A bare string would silently split into per-character ids.
        if isinstance(memory_ids, str) \
                or not isinstance(memory_ids, (list, tuple)) \
                or not memory_ids \
                or not all(isinstance(i, str) and i.strip()
                           for i in memory_ids):
            raise ValueError("memory_ids must be a non-empty list of id strings")
        return self._request("POST", "/promote-memories",
                             {"datapack_id": datapack_id.strip(),
                              "memory_ids": [i.strip()
                                             for i in memory_ids]})

    def ensure_datapack(self, name: str, description: str = "") -> dict:
        """Return existing datapack with this name, else create it."""
        # Validate before listing: a padded name must match the pack
        # create() would have made (else every call creates a dup),
        # and an invalid name/description must not slip through just
        # because a same-named pack already exists.
        clean = self._validate_datapack(name, description)
        listing = self.list_datapacks(limit=1000)  # max page: a pack
        # beyond the first 100 must match, not duplicate-create
        items = listing.get("items", []) if isinstance(listing, dict) else listing
        if not isinstance(items, list):
            # A malformed listing is not "no packs": creating here
            # would duplicate a pack we failed to see.
            raise MekoError(200, "MALFORMED",
                            "datapack listing items was not a list")
        for item in items:
            if isinstance(item, dict) and any(
                    isinstance(item.get(f), str)
                    and item[f].strip() == clean
                    for f in ("datapack_name", "name")):
                return item
        return self.create_datapack(clean, description)


class MekoBackedMemory:
    """SharedMemory + Meko sync: local store stays source of truth for
    conflict merge/provenance; Meko datapack is the shared persistence
    layer other agents connect to (via MCP). Degrades to local-only
    when no key / quota ceiling, and says so instead of failing."""

    def __init__(self, memory, client: MekoClient | None = None,
                 datapack_name: str = "contextcon-shared-memory",
                 mcp_client=None) -> None:
        if not callable(getattr(memory, "snapshot", None)):
            raise ValueError("memory must provide snapshot()")
        if client is not None and not (
                callable(getattr(client, "ensure_datapack", None))
                and callable(getattr(client, "describe_datapack", None))):
            raise ValueError("client must provide ensure/describe_datapack()")
        self.memory = memory
        self.client = client or MekoClient()
        self.datapack_name = datapack_name
        self.datapack_id: str | None = None
        # Honest until connect() actually succeeds: having a key is not
        # the same as being connected to Meko.
        self.mode = "local-stub"
        # Write-through channel (MCP memory_add); injectable for
        # offline fake-transport tests. None = local stub only.
        self.mcp_client = mcp_client
        self._synced: set[str] = set()       # idempotency keys sent
        self._pending: list[dict] = []       # queued sync payloads
        self._quota_stopped = False
        self._ingested: set[str] = set()     # remote idem keys read back
        self.last_recall: dict | None = None  # stats of latest search()

    # ---- write-through sync -------------------------------------------
    _SYNC_OPS = ("write", "conflict_accepted", "resolve_accept",
                 "corroborate")

    def _sync_text(self, entry, op, agent, source, confidence):
        idem = f"contextcon:{entry.key}:v{entry.version}:e{entry.id}"
        if op == "corroborate":
            idem += f":corroborate:{agent}"
        text = (f"{idem}\n{entry.key} = {entry.value} "
                f"(agent={agent}, source={source}, "
                f"confidence={confidence}, v{entry.version}, "
                f"supersedes=e{entry.supersedes}, op={op})")
        return idem, text

    def _try_sync(self, payload) -> str:
        if payload["idem"] in self._synced:
            return "synced"
        if self._quota_stopped:
            return "queued_local"
        mcp = self.mcp_client
        if mcp is None or not getattr(mcp, "available", True):
            return "local_stub"
        try:
            mcp.memory_add(payload["text"], agent_id=payload["agent"])
        except MekoQuotaError:
            self._quota_stopped = True
            self.mode = "local-stub"
            return "queued_local"
        except Exception:
            return "queued_local"
        self._synced.add(payload["idem"])
        return "synced"

    def write(self, key, value, *, agent, source, confidence=0.5,
              tags=()):
        """Local write first (never lost), then write-through sync of
        adjudicated facts only. Rejected/queued writes are NOT synced
        as facts, so rumours cannot pollute semantic search.
        Returns (entry, sync_status)."""
        entry = self.memory.write(key, value, agent=agent, source=source,
                                  confidence=confidence, tags=tags)
        audit = self.memory.audit_log()
        op = audit[-1]["op"] if audit else "write"
        if op not in self._SYNC_OPS:
            return entry, "skipped_rejected"
        idem, text = self._sync_text(entry, op, agent, source, confidence)
        payload = {"idem": idem, "text": text, "agent": agent,
                   "key": entry.key, "version": entry.version,
                   "entry_id": entry.id}
        status = self._try_sync(payload)
        if status == "queued_local" and all(
                q["idem"] != idem for q in self._pending):
            self._pending.append(payload)
        return entry, status

    def resolve(self, key, *, accept_incoming):
        entry = self.memory.resolve(key, accept_incoming=accept_incoming)
        if not accept_incoming:
            return entry, "skipped_rejected"
        idem, text = self._sync_text(entry, "resolve_accept", entry.agent,
                                     entry.source, entry.confidence)
        payload = {"idem": idem, "text": text, "agent": entry.agent,
                   "key": entry.key, "version": entry.version,
                   "entry_id": entry.id}
        status = self._try_sync(payload)
        if status == "queued_local" and all(
                q["idem"] != idem for q in self._pending):
            self._pending.append(payload)
        return entry, status

    def flush_pending(self) -> dict:
        """Retry queued syncs; same-key payloads go version-ascending
        so an old value never lands after a newer one."""
        sent = 0
        remaining = []
        for payload in sorted(self._pending,
                              key=lambda q: (q["key"], q["version"])):
            if self._try_sync(payload) == "synced":
                sent += 1
            else:
                remaining.append(payload)
        self._pending = remaining
        return {"sent": sent, "pending": len(remaining)}

    def decision_trace(self, key=None) -> list[dict]:
        trace = self.memory.decision_trace(key)
        pending_idem = {q["idem"] for q in self._pending}
        for rec in trace:
            idem = rec.get("idempotency_key")
            if rec["op"] == "corroborate" and rec["actor"].get("agent"):
                idem = f"{idem}:corroborate:{rec['actor']['agent']}"
            if idem in self._synced:
                rec["sync_status"] = "synced"
            elif idem in pending_idem:
                rec["sync_status"] = "queued_local"
        return trace

    # ---- cross-agent semantic recall (read-back) ---------------------
    _SYNCED_TEXT = re.compile(
        r"^contextcon:(?P<idem_key>.+?):v(?P<idem_v>\d+):e\d+"
        r"(?::corroborate:[^\n]+)?\n"
        r"(?P<key>.+?) = (?P<value>.*) \(agent=(?P<agent>.+), "
        r"source=(?P<source>.+), confidence=(?P<conf>[0-9]*\.?[0-9]+), "
        r"v(?P<v>\d+), supersedes=e\w+, op=(?P<op>\w+)\)$",
        re.DOTALL)

    @classmethod
    def _parse_synced(cls, text):
        """Parse a write-through text back into a fact, or None.

        Only our own adjudicated format is ingested: a semantic hit
        without parseable provenance (key/agent/source/confidence/
        version/op) is never turned into a local fact, so free-form
        memories cannot enter the store unattributed.
        """
        if not isinstance(text, str):
            return None
        m = cls._SYNCED_TEXT.match(text.strip())
        if not m or m["idem_key"] != m["key"] \
                or m["idem_v"] != m["v"] \
                or m["op"] not in cls._SYNC_OPS:
            return None
        try:
            conf = float(m["conf"])
        except ValueError:
            return None
        if not 0.0 <= conf <= 1.0 or not m["value"].strip():
            return None
        return {"idem": text.strip().split("\n", 1)[0],
                "key": m["key"].strip(), "value": m["value"].strip(),
                "agent": m["agent"].strip(),
                "source": m["source"].strip(), "confidence": conf,
                "version": int(m["v"]), "op": m["op"]}

    def recall_remote(self, query: str, *, agent_id: str = "contextcon",
                      limit: int = 5) -> dict:
        """Semantic read-back: another agent/session's adjudicated
        facts, recalled by meaning (synonyms included) via Meko MCP
        memory_search and ingested through the same local merge --
        so a higher-confidence local fact is not silently overwritten
        by a remote recall, and provenance survives the trip.

        Degrades honestly: no MCP / quota (402) / API failure returns
        local-only stats with `degraded` set, never raises, never pays.
        Repeat recalls of the same idempotency key do not re-ingest
        (no corroboration inflation).
        """
        stats = {"remote_hits": 0, "parsed": 0, "ingested": 0,
                 "skipped_unparsed": 0, "entries": [], "degraded": None}
        mcp = self.mcp_client
        if self._quota_stopped:
            stats["degraded"] = "quota_stopped"
        elif mcp is None or not getattr(mcp, "available", True) \
                or not callable(getattr(mcp, "memory_search", None)):
            stats["degraded"] = "no_mcp"
        else:
            try:
                out = mcp.memory_search(query, agent_id=agent_id,
                                        limit=limit)
            except MekoQuotaError:
                self._quota_stopped = True
                self.mode = "local-stub"
                stats["degraded"] = "quota_402"
                out = None
            except Exception:
                stats["degraded"] = "search_failed"
                out = None
            results = out.get("results") if isinstance(out, dict) else None
            if out is not None and not isinstance(results, list):
                stats["degraded"] = "malformed_results"
                results = []
            facts = []
            for hit in results or []:
                if not isinstance(hit, dict):
                    continue
                stats["remote_hits"] += 1
                fact = self._parse_synced(hit.get("memory")
                                          or hit.get("text") or "")
                if fact is None:
                    stats["skipped_unparsed"] += 1
                    continue
                score = hit.get("score")
                fact["score"] = score if isinstance(
                    score, (int, float)) and not isinstance(score, bool) \
                    else 0.0
                facts.append(fact)
            stats["parsed"] = len(facts)
            # Ingest oldest version first so version chains replay in
            # order; present best semantic score first.
            for fact in sorted(facts, key=lambda f: f["version"]):
                if fact["idem"] in self._ingested:
                    continue
                self._ingested.add(fact["idem"])
                self._synced.add(fact["idem"])  # never echo it back
                self.memory.write(
                    fact["key"], fact["value"], agent=fact["agent"],
                    source=fact["source"],
                    confidence=fact["confidence"],
                    tags=("meko-recall",))
                stats["ingested"] += 1
            seen = set()
            for fact in sorted(facts, key=lambda f: -f["score"]):
                if fact["key"] in seen:
                    continue
                seen.add(fact["key"])
                entry = self.memory.get(fact["key"])
                if entry is not None:
                    stats["entries"].append(entry)
        self.last_recall = {k: v for k, v in stats.items()
                            if k != "entries"}
        return stats

    def search(self, query: str, *, limit: int = 5,
               agent_id: str = "contextcon") -> list:
        """Hybrid recall behind the SharedMemory.search interface:
        Meko semantic hits (cross-agent, synonyms) first by score,
        then local token hits not already returned. This is what
        Agent.recall() calls, so a fresh agent with an empty local
        store can recall facts another agent synced earlier."""
        if not isinstance(limit, int) or isinstance(limit, bool) \
                or limit <= 0:
            return []
        remote = self.recall_remote(query, agent_id=agent_id,
                                    limit=limit)["entries"]
        out, seen = [], set()
        for entry in remote:
            if entry.key not in seen:
                seen.add(entry.key)
                out.append(entry)
        for entry in self.memory.search(query, limit=limit):
            if entry.key not in seen:
                seen.add(entry.key)
                out.append(entry)
        return out[:limit]

    def connect(self) -> str:
        try:
            if not self.client.available:
                self.mode = "local-stub"
                self.datapack_id = None
                return self.mode
            pack = self.client.ensure_datapack(
                self.datapack_name,
                "ContextCon multi-agent shared memory (provenance + conflict merge)")
            # Only a usable id counts as connected: a dict/list/blank
            # id would fake "meko" here and crash status() later.
            self.datapack_id = _clean_id(
                pack.get("datapack_id") or pack.get("id")
                if isinstance(pack, dict) else None)
            # A malformed/id-less pack is not a connection: stay honest.
            self.mode = "meko" if self.datapack_id else "local-stub"
        except Exception:
            # No key, quota ceiling, API error, network down (incl.
            # http.client errors, which are not OSError), an invalid
            # datapack_name, or a client missing available(): degrade
            # to local and say so; never crash, never pay.
            self.mode = "local-stub"
            self.datapack_id = None
        return self.mode

    def status(self) -> dict:
        try:
            local_keys = len(self.memory.snapshot())
        except Exception:
            local_keys = None
        if self.mode == "meko" and not self.datapack_id:
            self.mode = "local-stub"  # no pack id = not connected
        out = {"mode": self.mode, "datapack_id": self.datapack_id,
               "local_keys": local_keys}
        if self.mode == "meko" and self.datapack_id:
            try:
                info = self.client.describe_datapack(self.datapack_id)
            except Exception:
                out["mode"] = self.mode = "local-stub"
                out["meko_error"] = "describe failed; degraded to local"
                return out
            if not isinstance(info, dict):
                out["mode"] = self.mode = "local-stub"
                out["meko_error"] = "describe malformed; degraded to local"
                return out
            out["meko_memory_count"] = info.get("memory_count")
            out["meko_collective_memory_count"] = info.get(
                "collective_memory_count")
        return out


MCP_URL = "https://mcp.mekodata.ai/mcp"


class MekoMCPClient:
    """Minimal MCP (streamable HTTP, JSON-RPC) client for Meko memory.

    Live-verified 2026-12-19: initialize + tools/list (49 tools incl.
    memory_add/memory_search/conversation_create) over Bearer auth.
    Key never printed/logged; 402 surfaces as MekoQuotaError (stop,
    never pay). Transport injectable for offline tests.
    """

    def __init__(self, api_key: str | None = None, *,
                 url: str = MCP_URL, transport=None,
                 timeout: float = 30.0) -> None:
        self._key = _clean_key(api_key)
        self.url = _clean_url(url, "url")
        self._transport = _clean_transport(transport)
        self.timeout = _clean_timeout(timeout)
        self._id = 0
        self.conversation_id: str | None = None

    @property
    def available(self) -> bool:
        return bool(self._key)

    def _rpc(self, method: str, params: dict | None = None):
        if not self._key:
            raise MekoUnavailable("no Meko API key; MCP unavailable")
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id,
                           "method": method,
                           "params": params or {}}).encode()
        headers = {"Authorization": f"Bearer {self._key}",
                   "User-Agent": USER_AGENT,
                   "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        status, raw = _transport_result(self._transport(
            "POST", self.url, headers, body, self.timeout))
        text = raw.decode("utf-8", "replace") \
            if isinstance(raw, (bytes, bytearray)) else raw
        if self._key in text:
            text = text.replace(self._key, "[redacted]")
        if status == 402:
            raise MekoQuotaError("free-tier ceiling (402); stopping, not paying")
        payloads = []
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    payloads.append(json.loads(line[5:].strip()))
                except ValueError:
                    pass
        if not payloads:
            try:
                payloads = [json.loads(text)]
            except ValueError:
                # Empty/garbage body is not a JSON-RPC response;
                # returning {} would pretend the call succeeded.
                raise MekoError(status, "MALFORMED",
                                "MCP response was not JSON")
        # A notification (method, no result/error) is not the response,
        # whether it arrives instead of or after it; a response for a
        # different request id is not ours either. Id-less envelopes
        # are accepted (some servers omit it), wrong-id are not.
        candidates = [p for p in payloads if isinstance(p, dict)
                      and ("result" in p or "error" in p)]
        payload = next((p for p in candidates
                        if p.get("id") == self._id), None)
        if payload is None:
            payload = next((p for p in candidates
                            if p.get("id") is None), None)
        if payload is None:
            if status >= 400:
                payload = {}
            elif candidates or not any(isinstance(p, dict)
                                       for p in payloads):
                raise MekoError(status, "MALFORMED",
                                "MCP response was not a JSON-RPC "
                                "response to this request")
            else:
                raise MekoError(status, "MALFORMED",
                                "MCP response had no result")
        if status >= 400 or (isinstance(payload, dict) and payload.get("error")):
            # Server-controlled: "error" may be a bare string, not a dict.
            raw_err = payload.get("error", {}) if isinstance(payload, dict) else {}
            err = raw_err if isinstance(raw_err, dict) else (
                {"message": str(raw_err)} if raw_err else {})
            raise MekoError(status, str(err.get("code", "MCP")),
                            str(err.get("message", "MCP call failed"))[:200])
        if not isinstance(payload, dict):
            # A list/scalar body is not a JSON-RPC response; reporting
            # {} would pretend the call succeeded with no result.
            raise MekoError(status, "MALFORMED",
                            "MCP response was not an object")
        result = payload["result"]
        if not isinstance(result, dict):
            # Malformed result: fail honestly instead of crashing callers
            # with AttributeError or pretending the call succeeded.
            raise MekoError(status, "MALFORMED",
                            "MCP result was not an object")
        return result

    def connect(self) -> dict:
        result = self._rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "contextcon-shared-memory",
                           "version": "0.1"}})
        info = result.get("serverInfo", {})
        return info if isinstance(info, dict) else {}

    def list_tools(self) -> list:
        tools = self._rpc("tools/list").get("tools")
        if not isinstance(tools, list):
            # Missing/non-list tools is a malformed response, not
            # evidence the server has no tools.
            raise MekoError(200, "MALFORMED",
                            "tools/list result had no tools list")
        return [t["name"] for t in tools
                if isinstance(t, dict) and isinstance(t.get("name"), str)]

    def _call_tool(self, name: str, arguments: dict):
        result = self._rpc("tools/call",
                           {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise MekoError(200, "TOOL_ERROR",
                            str(result.get("content"))[:200])
        structured = result.get("structuredContent")
        if structured is not None:
            if not isinstance(structured, dict):
                raise MekoError(200, "MALFORMED",
                                "tool structuredContent was not an object")
            return structured
        content = result.get("content", [])
        texts = [c.get("text", "") for c in content
                 if isinstance(c, dict) and isinstance(c.get("text"), str)] \
            if isinstance(content, list) else []
        joined = "\n".join(texts)
        if not joined.strip():
            # An empty tool result carries no evidence the call did
            # anything (e.g. memory_add stored nothing); reporting
            # {"text": ""} would fake success.
            raise MekoError(200, "MALFORMED",
                            "tool result was empty")
        try:
            parsed = json.loads(joined)
        except ValueError:
            return {"text": joined}
        if not isinstance(parsed, dict):
            raise MekoError(200, "MALFORMED",
                            "tool text result was not an object")
        return parsed

    def ensure_conversation(self) -> str:
        # A preset id (restored state / caller assignment) must be a
        # usable id string; junk would be sent verbatim to the server.
        self.conversation_id = _clean_id(self.conversation_id)
        if not self.conversation_id:
            out = self._call_tool("conversation_create", {})
            cid = None
            if isinstance(out, dict):
                conv = out.get("conversation")
                cid = _clean_id(
                    out.get("conversation_id") or out.get("id")
                    or (conv.get("id") if isinstance(conv, dict)
                        else None))
            if not cid:
                raise MekoError(200, "NO_CONVERSATION",
                                "conversation_create returned no usable id")
            self.conversation_id = cid
        return self.conversation_id

    @staticmethod
    def _validate_agent_id(agent_id: str) -> str:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        return agent_id.strip()

    def memory_add(self, text: str, agent_id: str = "contextcon") -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        agent_id = self._validate_agent_id(agent_id)
        cid = self.ensure_conversation()
        return self._call_tool("memory_add", {
            "text": text, "conversation_id": cid, "agent_id": agent_id})

    def memory_search(self, query: str, agent_id: str = "contextcon",
                      limit: int = 5) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        agent_id = self._validate_agent_id(agent_id)
        if not isinstance(limit, int) or isinstance(limit, bool) \
                or limit <= 0:
            raise ValueError("limit must be a positive int")
        cid = self.ensure_conversation()
        return self._call_tool("memory_search", {
            "query": query, "conversation_id": cid,
            "agent_id": agent_id, "limit": limit})
