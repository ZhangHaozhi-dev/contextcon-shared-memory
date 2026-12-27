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
from dataclasses import dataclass, replace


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


def _copy(entry: MemoryEntry) -> MemoryEntry:
    """Defensive copy: internal entries never escape, so callers cannot
    rewrite stored facts/confidence without an audit record."""
    return replace(entry)


def _tokens(text: str) -> set[str]:
    """Word tokens plus CJK unigrams/bigrams: a Chinese fact like
    截止日期一月 must match the query 截止 without a segmenter.
    (Synonyms still do not match -- that is Meko semantic search.)"""
    text = text.lower()
    out = set(re.findall(r"[^\W_]+", text))
    if text.isascii():
        return out  # fast path: benchmark corpus stays at full speed
    for run in re.findall(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7a3]+", text):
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
        # Token cache for search: keyed by everything that can change
        # an entry's searchable text (corroboration merges tags and
        # may raise confidence, so both are part of the key).
        self._token_cache: dict[tuple, tuple[set[str], set[str]]] = {}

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
        if isinstance(tags, (str, bytes, dict)):
            raise ValueError("tags must be a tuple/list of strings")
        try:
            tags = tuple(tags)  # materialise first: generators must not
        except TypeError:       # be exhausted by validation then lost
            raise ValueError("tags must be a tuple/list of strings")
        if not all(isinstance(t, str) for t in tags):
            raise ValueError("tags must be a tuple/list of strings")
        # Normalise identity fields: " deadline " and "deadline" are
        # the same fact, not two keys with split provenance. Tags:
        # strip, drop empties, dedupe (order preserved).
        key, agent, source = key.strip(), agent.strip(), source.strip()
        value = value.strip()  # " hello " corroborates "hello", not a conflict
        tags = tuple(dict.fromkeys(
            t.strip() for t in tags if t.strip()))
        entry = MemoryEntry(
            id=next(self._ids), key=key, value=value, agent=agent,
            source=source, confidence=confidence, ts=time.time(), tags=tags,
        )
        existing = self._current.get(key)
        if existing is None or existing.value == value:
            if existing is not None:  # corroboration: same fact, new witness
                # A higher-confidence witness (e.g. official source)
                # must raise the stored confidence, or a later
                # mid-confidence write would overwrite a corroborated
                # fact. Tags merge so the witness's labels are searchable.
                if confidence > existing.confidence:
                    existing.confidence = confidence
                if tags:
                    existing.tags = tuple(dict.fromkeys(
                        (*existing.tags, *tags)))
                self._audit.append({"op": "corroborate", "ts": time.time(), "key": key,
                                    "agent": agent, "source": source,
                                    "confidence": confidence,
                                    "entry": existing.id})
                return _copy(existing)
            self._current[key] = entry
            self._history.append(entry)
            self._audit.append({"op": "write", "ts": time.time(), "key": key, "agent": agent, "source": source,
                                "confidence": confidence,
                                "entry": entry.id})
            return _copy(entry)

        # Conflict: same key, different value.
        entry.version = existing.version + 1
        entry.supersedes = existing.id
        if self.merge_strategy == "queue":
            self._conflicts.append(Conflict(key, existing, entry, "queued",
                                            "manual resolution required"))
            self._audit.append({"op": "conflict_queued", "ts": time.time(), "key": key,
                                "agent": agent, "source": source, "confidence": confidence, "entry": entry.id})
            return _copy(existing)
        # Calibration feedback: once a source has >=3 decided writes,
        # its self-reported confidence is shrunk by its empirical win
        # rate (eff = conf * (0.5 + 0.5*win_rate)), so a repeatedly
        # rejected source cannot win on bluster alone. Both sides are
        # calibrated symmetrically from the audit log as it stood
        # before this conflict; cold-start sources keep raw confidence.
        eff_in = self.effective_confidence(source, entry.confidence)
        eff_existing = self.effective_confidence(
            existing.source, existing.confidence)
        incoming_wins = (
            self.merge_strategy == "latest"
            or eff_in >= eff_existing
        )
        if incoming_wins:
            self._current[key] = entry
            self._history.append(entry)
            self._conflicts.append(Conflict(
                key, existing, entry, "accepted_incoming",
                f"{self.merge_strategy}: {entry.confidence} vs {existing.confidence}"))
            self._audit.append({"op": "conflict_accepted", "ts": time.time(), "key": key,
                                "agent": agent, "source": source, "confidence": confidence, "entry": entry.id})
            return _copy(entry)
        self._conflicts.append(Conflict(
            key, existing, entry, "kept_existing",
            f"confidence {entry.confidence} < {existing.confidence}"))
        self._audit.append({"op": "conflict_rejected", "ts": time.time(), "key": key,
                            "agent": agent, "source": source, "confidence": confidence, "entry": entry.id})
        return _copy(existing)

    def resolve(self, key: str, *, accept_incoming: bool) -> MemoryEntry:
        """Manually resolve the oldest queued conflict for key."""
        if not isinstance(key, str):
            raise ValueError("key must be a string")
        key = key.strip()
        if not isinstance(accept_incoming, bool):
            # A truthy string like "no" must not silently accept.
            raise ValueError("accept_incoming must be a bool")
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
                    self._audit.append({"op": "resolve_accept", "ts": time.time(), "key": key,
                                        "entry": c.incoming.id})
                    return _copy(c.incoming)
                c.resolution = "resolved_kept"
                current = self._current.get(key, c.existing)
                self._audit.append({"op": "resolve_keep", "ts": time.time(), "key": key,
                                    "entry": current.id})
                return _copy(current)  # earlier resolve may have moved it
        raise KeyError(f"no queued conflict for {key!r}")

    # ---- read path ------------------------------------------------------
    def get(self, key: str) -> MemoryEntry | None:
        if not isinstance(key, str):
            raise ValueError("key must be a string")
        entry = self._current.get(key.strip())
        return _copy(entry) if entry is not None else None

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
            cache_key = (e.id, e.version, e.confidence, e.tags, e.value)
            cached = self._token_cache.get(cache_key)
            if cached is None:
                cached = (_tokens(f"{e.key} {' '.join(e.tags)}"),
                          _tokens(e.value))
                self._token_cache[cache_key] = cached
            key_tokens, value_tokens = cached
            overlap = 2 * len(q & key_tokens) + len(q & value_tokens)
            if overlap:
                scored.append((overlap * (0.5 + e.confidence), e))
        scored.sort(key=lambda t: (-t[0], -t[1].ts))
        return [_copy(e) for _, e in scored[:limit]]

    # ---- provenance / introspection ------------------------------------
    def provenance(self, key: str) -> list[MemoryEntry]:
        """Full version chain for a key, oldest first."""
        if not isinstance(key, str):
            raise ValueError("key must be a string")
        return [_copy(e) for e in self._history
                if e.key == key.strip()]

    def conflicts(self) -> list[Conflict]:
        # Defensive copies: callers must not rewrite resolution state
        # (e.g. flip a resolved conflict back to "queued" to re-resolve).
        return [replace(c, existing=_copy(c.existing),
                        incoming=_copy(c.incoming))
                for c in self._conflicts]

    def audit_log(self) -> list[dict]:
        # Defensive copies: the audit trail is the product's claim, so
        # mutating a returned record must not rewrite history.
        return [dict(a) for a in self._audit]


    def decision_trace(self, key: str | None = None) -> list[dict]:
        """Export audit+conflicts+provenance as decision records.

        Each record answers: what is believed after this event, who
        wrote it, who it challenged, and why the merge decided so.
        sync_status here is local-only; MekoBackedMemory overrides it
        with the real write-through outcome.
        """
        if key is not None:
            if not isinstance(key, str):
                raise ValueError("key must be a string")
            key = key.strip()
        by_id = {e.id: e for e in self._history}
        for c in self._conflicts:
            by_id.setdefault(c.incoming.id, c.incoming)
            by_id.setdefault(c.existing.id, c.existing)
        conflict_by_incoming = {c.incoming.id: c for c in self._conflicts}
        out = []
        for seq, a in enumerate(self._audit, 1):
            if key is not None and a["key"] != key:
                continue
            entry = by_id.get(a.get("entry"))
            conflict = conflict_by_incoming.get(a.get("entry"))
            op = a["op"]
            if op in ("conflict_rejected", "conflict_queued",
                      "resolve_keep") and conflict is not None:
                value_after = conflict.existing.value
            elif entry is not None:
                value_after = entry.value
            else:
                value_after = None
            incumbent = challenger = None
            if conflict is not None:
                e, i = conflict.existing, conflict.incoming
                incumbent = {"entry_id": e.id, "value": e.value,
                             "agent": e.agent, "confidence": e.confidence,
                             "version": e.version}
                challenger = {"entry_id": i.id, "value": i.value,
                              "agent": i.agent, "confidence": i.confidence,
                              "version": i.version, "supersedes": i.supersedes}
            elif entry is not None:
                challenger = {"entry_id": entry.id, "value": entry.value,
                              "agent": entry.agent,
                              "confidence": entry.confidence,
                              "version": entry.version,
                              "supersedes": entry.supersedes}
            syncable = op in ("write", "conflict_accepted",
                              "resolve_accept", "corroborate")
            out.append({
                "trace_id": f"dt-{seq:04d}",
                "ts": a.get("ts"),
                "op": op,
                "key": a["key"],
                "value_after": value_after,
                "actor": {"agent": a.get("agent"),
                          "source": a.get("source"),
                          "confidence": a.get("confidence")},
                "incumbent": incumbent,
                "challenger": challenger,
                "strategy": self.merge_strategy,
                "resolution": conflict.resolution if conflict else None,
                "reason": conflict.reason if conflict else None,
                "sync_status": "local_stub" if syncable
                               else "skipped_rejected",
                "idempotency_key": (
                    f"contextcon:{a['key']}:v{entry.version}:e{entry.id}"
                    if entry is not None else None),
            })
        return out

    def effective_confidence(self, source: str, confidence: float) -> float:
        """Self-reported confidence shrunk by empirical reliability.

        Cold start (<3 decided writes for this source): raw confidence,
        no penalty for being new. Otherwise eff = conf*(0.5+0.5*win_rate)
        with the Laplace-smoothed win rate from source_reliability():
        a source that always loses keeps only ~half its claimed
        confidence; a source that always wins keeps nearly all of it.
        """
        for s in self.source_reliability(by="source"):
            if s["name"] == source and s["decided"] >= 3:
                return confidence * (0.5 + 0.5 * s["win_rate"])
        return confidence

    def source_reliability(self, by: str = "source") -> list[dict]:
        """Empirical reliability per agent/source, from the audit log.

        Confidence is self-reported; this is the calibration check on
        it. For each agent (or source) it counts how its writes fared
        -- accepted as fact, corroborated by another witness, rejected
        in a conflict, or queued for a human -- and reports a
        Laplace-smoothed win rate over decided writes, so a source
        with one lucky write does not read as 100% trustworthy.
        Queued writes are undecided and excluded from the rate.
        Sorted most-reliable first; ties by decided volume.
        """
        if by not in ("agent", "source"):
            raise ValueError("by must be 'agent' or 'source'")
        stats: dict[str, dict] = {}
        for a in self._audit:
            name = a.get(by)
            if not name:
                continue  # resolve events carry no actor
            s = stats.setdefault(name, {"name": name, "accepted": 0,
                                        "corroborated": 0, "rejected": 0,
                                        "queued": 0})
            op = a["op"]
            if op in ("write", "conflict_accepted"):
                s["accepted"] += 1
            elif op == "corroborate":
                s["corroborated"] += 1
            elif op == "conflict_rejected":
                s["rejected"] += 1
            elif op == "conflict_queued":
                s["queued"] += 1
        out = []
        for s in stats.values():
            decided = s["accepted"] + s["corroborated"] + s["rejected"]
            wins = s["accepted"] + s["corroborated"]
            out.append({**s, "decided": decided,
                        "win_rate": (wins + 1) / (decided + 2)})
        out.sort(key=lambda s: (-s["win_rate"], -s["decided"], s["name"]))
        return out

    def snapshot(self) -> dict[str, str]:
        return {k: e.value for k, e in sorted(self._current.items())}
