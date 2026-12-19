"""Shared memory layer for multi-agent systems (ContextCon prototype).

Pure-stdlib, zero-cost: no network, no paid APIs. Every write carries
provenance (agent + source + confidence); conflicting writes to the same
key are detected and merged by an explicit strategy instead of silently
overwriting.
"""
from __future__ import annotations

import itertools
import re
import time
from dataclasses import dataclass


@dataclass
class MemoryEntry:
    id: int
    key: str
    value: str
    agent: str
    source: str
    confidence: float
    ts: float
    version: int = 1
    supersedes: int | None = None
    tags: tuple[str, ...] = ()


@dataclass
class Conflict:
    key: str
    existing: MemoryEntry
    incoming: MemoryEntry
    resolution: str  # "kept_existing" | "accepted_incoming" | "queued"
    reason: str


def _tokens(text: str) -> set[str]:
    """Word tokens plus CJK unigrams/bigrams: a Chinese fact like
    截止日期一月 must match the query 截止 without a segmenter.
    (Synonyms still do not match -- that is Meko semantic search.)"""
    text = text.lower()
    out = set(re.findall(r"[^\W_]+", text))
    if text.isascii():
        return out  # fast path: benchmark corpus stays at full speed
    for run in re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]+", text):
        out.update(run)
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    return out


class SharedMemory:
    """Key-addressed shared memory with conflict merge + provenance.

    merge_strategy:
      - "confidence": higher confidence wins; tie -> newer wins.
      - "latest":     newest write always wins.
      - "queue":      never auto-merge; conflicts wait for resolve().
    """

    def __init__(self, merge_strategy: str = "confidence") -> None:
        if merge_strategy not in ("confidence", "latest", "queue"):
            raise ValueError(f"unknown merge_strategy: {merge_strategy}")
        self.merge_strategy = merge_strategy
        self._current: dict[str, MemoryEntry] = {}
        self._history: list[MemoryEntry] = []
        self._conflicts: list[Conflict] = []
        self._audit: list[dict] = []
        self._ids = itertools.count(1)

    # ---- write path -----------------------------------------------------
    def write(self, key: str, value: str, *, agent: str, source: str,
              confidence: float = 0.5, tags: tuple[str, ...] = ()) -> MemoryEntry:
        if not isinstance(key, str) or not key.strip() \
                or not isinstance(value, str) or not value.strip():
            raise ValueError("key and value must be non-empty strings")
        if not isinstance(agent, str) or not agent.strip() \
                or not isinstance(source, str) or not source.strip():
            raise ValueError("agent and source must be non-empty strings "
                             "(provenance is mandatory)")
        if isinstance(confidence, bool) \
                or not isinstance(confidence, (int, float)) \
                or not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be a number in [0, 1]")
        if isinstance(tags, str):
            raise ValueError("tags must be a tuple/list of strings")
        try:
            tags = tuple(tags)  # materialise first: generators must not
        except TypeError:       # be exhausted by validation then lost
            raise ValueError("tags must be a tuple/list of strings")
        if not all(isinstance(t, str) for t in tags):
            raise ValueError("tags must be a tuple/list of strings")
        entry = MemoryEntry(
            id=next(self._ids), key=key, value=value, agent=agent,
            source=source, confidence=confidence, ts=time.time(), tags=tags,
        )
        existing = self._current.get(key)
        if existing is None or existing.value == value:
            if existing is not None:  # corroboration: keep, bump nothing
                self._audit.append({"op": "corroborate", "key": key,
                                    "agent": agent, "source": source,
                                    "confidence": confidence,
                                    "entry": existing.id})
                return existing
            self._current[key] = entry
            self._history.append(entry)
            self._audit.append({"op": "write", "key": key, "agent": agent,
                                "entry": entry.id})
            return entry

        # Conflict: same key, different value.
        entry.version = existing.version + 1
        entry.supersedes = existing.id
        if self.merge_strategy == "queue":
            self._conflicts.append(Conflict(key, existing, entry, "queued",
                                            "manual resolution required"))
            self._audit.append({"op": "conflict_queued", "key": key,
                                "agent": agent, "entry": entry.id})
            return existing
        incoming_wins = (
            self.merge_strategy == "latest"
            or entry.confidence >= existing.confidence
        )
        if incoming_wins:
            self._current[key] = entry
            self._history.append(entry)
            self._conflicts.append(Conflict(
                key, existing, entry, "accepted_incoming",
                f"{self.merge_strategy}: {entry.confidence} vs {existing.confidence}"))
            self._audit.append({"op": "conflict_accepted", "key": key,
                                "agent": agent, "entry": entry.id})
            return entry
        self._conflicts.append(Conflict(
            key, existing, entry, "kept_existing",
            f"confidence {entry.confidence} < {existing.confidence}"))
        self._audit.append({"op": "conflict_rejected", "key": key,
                            "agent": agent, "entry": entry.id})
        return existing

    def resolve(self, key: str, *, accept_incoming: bool) -> MemoryEntry:
        """Manually resolve the oldest queued conflict for key."""
        for c in self._conflicts:
            if c.key == key and c.resolution == "queued":
                # Keep the conflict record (audit trail); just mark it
                # resolved so it cannot be resolved twice.
                if accept_incoming:
                    current = self._current.get(key, c.existing)
                    c.incoming.version = current.version + 1
                    c.incoming.supersedes = current.id
                    c.resolution = "resolved_accepted"
                    self._current[key] = c.incoming
                    self._history.append(c.incoming)
                    self._audit.append({"op": "resolve_accept", "key": key,
                                        "entry": c.incoming.id})
                    return c.incoming
                c.resolution = "resolved_kept"
                current = self._current.get(key, c.existing)
                self._audit.append({"op": "resolve_keep", "key": key,
                                    "entry": current.id})
                return current  # an earlier resolve may have moved it
        raise KeyError(f"no queued conflict for {key!r}")

    # ---- read path ------------------------------------------------------
    def get(self, key: str) -> MemoryEntry | None:
        return self._current.get(key)

    def search(self, query: str, *, limit: int = 5) -> list[MemoryEntry]:
        """Field-weighted token retrieval, confidence-weighted.

        Key/tag matches count double value matches: a fact *about* the
        queried topic outranks one that merely mentions it in passing
        (cross-reference distractors in benchmark.py measure this).
        """
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            return []
        q = _tokens(query)
        if not q:
            return []
        scored = []
        for e in self._current.values():
            key_tokens = _tokens(f"{e.key} {' '.join(e.tags)}")
            value_tokens = _tokens(e.value)
            overlap = 2 * len(q & key_tokens) + len(q & value_tokens)
            if overlap:
                scored.append((overlap * (0.5 + e.confidence), e))
        scored.sort(key=lambda t: (-t[0], -t[1].ts))
        return [e for _, e in scored[:limit]]

    # ---- provenance / introspection ------------------------------------
    def provenance(self, key: str) -> list[MemoryEntry]:
        """Full version chain for a key, oldest first."""
        return [e for e in self._history if e.key == key]

    def conflicts(self) -> list[Conflict]:
        return list(self._conflicts)

    def audit_log(self) -> list[dict]:
        return list(self._audit)

    def snapshot(self) -> dict[str, str]:
        return {k: e.value for k, e in sorted(self._current.items())}
