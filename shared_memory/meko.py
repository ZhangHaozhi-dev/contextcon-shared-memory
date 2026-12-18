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


def load_api_key(secret_file: Path = _SECRET_FILE) -> str | None:
    env = os.environ.get("MEKO_API_KEY", "").strip()
    if env:
        return env
    try:
        key = secret_file.read_text().strip()
    except OSError:
        return None
    return key or None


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
        self._key = api_key if api_key is not None else load_api_key()
        self.base_url = base_url.rstrip("/")
        self._transport = transport or _urllib_transport
        self.timeout = timeout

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
        status, raw = self._transport(
            method, self.base_url + path, headers, body, self.timeout)
        try:
            data = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            data = {}
        if status == 402:
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise MekoQuotaError(
                f"free-tier ceiling ({err.get('code', '402')}); stopping, not paying")
        if status >= 400:
            err = data.get("error", {}) if isinstance(data, dict) else {}
            message = str(err.get("message", "request failed"))
            if self._key and self._key in message:
                # A server echoing the key back must not leak it into logs.
                message = message.replace(self._key, "[redacted]")
            raise MekoError(status, err.get("code", "UNKNOWN"), message)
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

    def create_datapack(self, name: str, description: str = ""):
        # Official validation: 3..60 chars, no HTML tag.
        if not isinstance(name, str) or not 3 <= len(name.strip()) <= 60 \
                or "<" in name or ">" in name:
            raise ValueError("datapack name must be 3..60 chars, no HTML")
        payload: dict = {"name": name.strip()}
        if description:
            payload["description"] = description
        return self._request("POST", "/datapacks", payload)

    def describe_datapack(self, datapack_id: str):
        return self._request(
            "GET", "/datapacks/" + urllib.parse.quote(
                str(datapack_id), safe=""))

    def promote_memories(self, datapack_id: str, memory_ids: list):
        """POST /promote-memories -- share private memories into the pack."""
        return self._request("POST", "/promote-memories",
                             {"datapack_id": datapack_id,
                              "memory_ids": list(memory_ids)})

    def ensure_datapack(self, name: str, description: str = "") -> dict:
        """Return existing datapack with this name, else create it."""
        listing = self.list_datapacks()
        items = listing.get("items", []) if isinstance(listing, dict) else listing
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and (
                    item.get("datapack_name") == name
                    or item.get("name") == name):
                return item
        return self.create_datapack(name, description)


class MekoBackedMemory:
    """SharedMemory + Meko sync: local store stays source of truth for
    conflict merge/provenance; Meko datapack is the shared persistence
    layer other agents connect to (via MCP). Degrades to local-only
    when no key / quota ceiling, and says so instead of failing."""

    def __init__(self, memory, client: MekoClient | None = None,
                 datapack_name: str = "contextcon-shared-memory") -> None:
        self.memory = memory
        self.client = client or MekoClient()
        self.datapack_name = datapack_name
        self.datapack_id: str | None = None
        # Honest until connect() actually succeeds: having a key is not
        # the same as being connected to Meko.
        self.mode = "local-stub"

    def connect(self) -> str:
        if not self.client.available:
            self.mode = "local-stub"
            return self.mode
        try:
            pack = self.client.ensure_datapack(
                self.datapack_name,
                "ContextCon multi-agent shared memory (provenance + conflict merge)")
            self.datapack_id = pack.get("datapack_id") or pack.get("id")
            self.mode = "meko"
        except (MekoUnavailable, MekoQuotaError, MekoError, OSError):
            # No key, quota ceiling, API error or network down: degrade
            # to local and say so; never crash, never pay.
            self.mode = "local-stub"
            self.datapack_id = None
        return self.mode

    def status(self) -> dict:
        out = {"mode": self.mode, "datapack_id": self.datapack_id,
               "local_keys": len(self.memory.snapshot())}
        if self.mode == "meko" and self.datapack_id:
            try:
                info = self.client.describe_datapack(self.datapack_id)
            except (MekoUnavailable, MekoQuotaError, MekoError, OSError):
                out["mode"] = self.mode = "local-stub"
                out["meko_error"] = "describe failed; degraded to local"
                return out
            out["meko_memory_count"] = info.get("memory_count")
            out["meko_collective_memory_count"] = info.get(
                "collective_memory_count")
        return out
