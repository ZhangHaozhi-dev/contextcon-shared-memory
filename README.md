# Shared Memory with Provenance — multi-agent memory that can show its work

Built for **ContextCon: Remember Everything** (Meko by YugabyteDB),
theme **07 Best auditability — "Show Your Work"** (answer "why did the
agent do that?" in 2 minutes). Deadline 2027-01-17 23:59 PT
(2027-01-18 15:59 Beijing). Live demo:
https://zhanghaozhi-dev.github.io/contextcon-shared-memory/ ·
Source: https://github.com/ZhangHaozhi-dev/contextcon-shared-memory
Agents that share memory also share each other's mistakes: one agent's
rumour silently overwrites another's verified fact, and nobody can answer
"why do we believe this?" afterwards. This project is a shared-memory
layer where **every write carries provenance** (agent, source,
confidence), **conflicts are merged by an explicit strategy** instead of
silently overwriting, and **every decision is in an audit log**.
[Meko](https://docs.mekodata.ai/reference/datapack-api/) is the shared
persistence layer underneath; the local layer owns merge policy and
provenance. Pure Python standard library — zero dependencies, zero cost
to run.

## Quickstart (60 seconds, offline)

```bash
python3 demo.py                          # three agents, one conflict, provenance
python3 demo_meko.py                     # Meko wiring, offline by default
python3 -m unittest discover -s tests -v # 65 tests
python3 benchmark.py                     # seeded metrics (~15 s, see BENCHMARK.md)
```

No install step, no network, no API key needed for any of the above.
Open `docs/index.html` in a browser for a static, client-side port of
the demo — also live at
https://zhanghaozhi-dev.github.io/contextcon-shared-memory/
(GitHub Pages from `docs/`, see `DEPLOY.md`).

Expected `demo.py` output (abridged):

```
== shared snapshot ==
  budget_rule = local/free model only, stop at quota
  deadline = 2027-01-18 15:59 Beijing
  plan = ship shared-memory prototype first

== conflicts ==
  deadline: kept_existing (confidence 0.4 < 0.95)

== provenance: deadline ==
  v1 '2027-01-18 15:59 Beijing' by researcher src=official rules page conf=0.95
```

The planner's second-hand deadline (confidence 0.40) lost to the
researcher's official-source value (0.95) — and the rejection itself is
on record, so the team can audit *why* the rumour didn't stick.

## How it works

```
 researcher ─┐
 planner ────┼─► SharedMemory ──► conflict merge ──► current facts
 reviewer ───┘   (provenance,      (confidence /      + version chains
                  audit log)        latest / queue)   + conflict records
                        │
                        ▼
                 MekoBackedMemory ──► Meko datapack (REST)
                        │              shared persistence across
                        ▼              agents / sessions
                 BudgetGuard ──► local/free model only;
                                 hard stop at quota, never a paid fallback
```

- **Writes carry provenance.** `write(key, value, agent, source,
  confidence, tags)`; version chains (`supersedes`) keep the full
  history of accepted values. Rejected writes never enter the history —
  they live in the conflict record and audit log.
- **Three merge strategies.** `confidence` (higher confidence wins, ties
  go to the newer write), `latest` (last writer wins), `queue` (never
  auto-merge; a human calls `resolve()`). Corroboration — same value
  from another agent — is recorded, not treated as a conflict.
- **Field-weighted retrieval.** Token overlap where key/tag matches
  count double value mentions (a fact *about* the topic outranks one
  that mentions it in passing), weighted by confidence.
- **Zero-cost hard stop.** `BudgetGuard` counts tokens against a
  free/local budget and raises `QuotaExhausted` at the ceiling. There
  is no paid API to fall back to, by design.

## Measured results

Seeded, synthetic, fully offline — reproduce with `python3 benchmark.py`
(full report and methodology in [BENCHMARK.md](BENCHMARK.md)):

| Metric | Result |
|---|---|
| Conflict-merge accuracy, `confidence` (1,000 true-vs-false collisions, noisy confidence, random order) | **98.7%** |
| Same data, `latest` (last-writer-wins) / `queue` (first-writer kept) | 49.8% / 50.2% |
| Conflicts detected / provenance complete / audit coverage | 1000/1000 · 100% · 100% |
| Corroboration false-conflict rate | 0/200 |
| Retrieval, exact queries (240 entries, distractors + tag noise): Hit@1 / Recall@5 / MRR | 97.9% / 79.2% / 0.990 |
| Retrieval, synonym queries (domain word absent from corpus) | 8.3% Hit@1 — the gap Meko semantic search closes |
| Context tokens per query: stuff-all vs top-5 retrieval | ~5,958 → ~127 (**−97.9%**) |
| Budget guard | hard stop at quota, 0 paid fallbacks |

Honesty notes: confidence in the benchmark is noisy (15% of false
writes are overconfident, 10% of true writes tentative), so 98.7% is a
policy measurement, not a rigged 100%. The synonym-query weakness of
token overlap is reported, not hidden — it is exactly what Meko's
semantic search (MCP) is for.

## Meko integration

- Official Datapack REST API (`https://api.mekodata.ai/api/v1`,
  `Authorization: Bearer <key>` + mandatory `User-Agent`): health,
  datapack list/create/describe, memory promotion, ensure-datapack
  (reuse-or-create). Implemented in `shared_memory/meko.py`, tested
  offline against a fake transport (auth headers, 402 quota handling,
  error messages that never leak the key).
- Key loading: `$MEKO_API_KEY` or `.secrets/meko_api_key` (0600,
  gitignored). The key is never printed, logged, or embedded in errors.
  No key → the adapter reports unavailable and everything degrades to
  the local store. Free-tier ceiling (HTTP 402) raises
  `MekoQuotaError` — stop, never pay.
- Live check (optional, needs a free Meko key):
  `python3 demo_meko.py --live` — health + ensure datapack.
- **MCP wired (live-verified 2026-12-19):** `MekoMCPClient` speaks
  streamable-HTTP JSON-RPC to `https://mcp.mekodata.ai/mcp`
  (initialize → tools/list, 49 tools → conversation_create →
  memory_add → memory_search; probe memory added and retrieved with
  score, free tier, no card). Local writes now write-through sync to
  Meko via MCP `memory_add` (`MekoBackedMemory.write`): only
  adjudicated facts sync (first write / accepted conflict / manual
  resolve-accept / corroboration); rejected and queued writes are
  never synced as facts, so rumours cannot pollute semantic search.
  Sync failure or HTTP 402 queues locally (`flush_pending()` retries,
  same-key version-ascending, idempotency-key deduped) and never
  loses the local write or pays. Offline fake-transport benchmark
  S1-S3 in BENCHMARK.md; live write-through verified 2026-12-27 (accepted write synced via MCP memory_add and retrieved by memory_search; rejected rumour skipped_rejected; free-tier key, no 402 hit).
- **Cross-agent semantic recall (read-back, live-verified 2026-12-27):**
  `MekoBackedMemory.search()` is hybrid recall behind the same
  interface `Agent.recall()` calls: Meko MCP `memory_search` hits
  first (by meaning, synonyms included), then local token hits.
  Only our adjudicated write-through format is ingested -- key,
  value, agent, source, confidence and version are parsed back and
  replayed through the local merge, so provenance survives and a
  higher-confidence local fact is not silently overwritten by a
  remote recall (the rejection is audited). Free-form semantic hits
  without parseable provenance are counted and skipped, never turned
  into unattributed facts; repeat recalls dedupe by idempotency key
  (no corroboration inflation); no-MCP/402/failure degrades to
  local-only with `last_recall["degraded"]` set. Live proof: a fresh
  agent with an empty local store recalled another agent's synced
  fact from a synonym query sharing no tokens with it, provenance
  intact (tests/test_recall.py, 6 cases, fake transport).

## Repository layout

```
shared_memory/store.py   SharedMemory: writes, merge, retrieval, provenance, audit
shared_memory/meko.py    Meko REST adapter + MekoBackedMemory (local-stub degrade)
shared_memory/model.py   LocalStubModel + BudgetGuard (quota hard stop)
shared_memory/agents.py  Agent: remember / recall / summarize via shared memory only
demo.py                  three-agent conflict demo
demo_meko.py             Meko wiring demo (offline default, --live to call Meko)
benchmark.py             seeded metrics; --write regenerates BENCHMARK.md
docs/index.html          static interactive demo (GitHub-Pages-ready, see DEPLOY.md)
tests/                   65 unittest cases (store, Meko adapter, benchmark pieces)
PRESENTATION.md          slide outline + <5-minute demo-video script
DEPLOY.md                zero-cost online-demo hosting verification
```

## Answer "why do we believe this?" in 2 minutes

`python3 demo.py --trace` prints the decision-trace as JSONL: one
record per audit event with `value_after`, `actor`
(agent/source/confidence), `incumbent` vs `challenger`,
`resolution`/`reason`, real event `ts`, `sync_status` and the
`idempotency_key` that also heads the synced Meko text. Grep the key,
read resolution + reason + actor: that is the whole answer, no
replaying chat logs. Programmatic: `mem.decision_trace(key)`.

## Limitations & roadmap

- Local retrieval alone is token overlap: no synonyms, no embeddings
  (8.3% synonym Hit@1 above). With a Meko key, hybrid recall closes
  that gap via MCP semantic search (above); offline/no-key it remains
  token-only and says so via `last_recall["degraded"]`.
- Search is a linear scan (tens of ms mean at 10,000 entries,
  machine-dependent — see BENCHMARK.md): fine at demo scale, first
  thing to index beyond that.
- Confidence is self-reported by agents, so merge decisions consume
  the calibration check: after >=3 decided writes, a source's
  confidence is shrunk by its Laplace-smoothed win rate
  (`effective_confidence()`, eff = conf*(0.5+0.5*win_rate)), so a
  repeatedly rejected source cannot win on bluster; cold-start
  sources keep raw confidence. This lifts seeded conflict accuracy
  88.7% -> 98.7% (same synthetic setup, BENCHMARK.md) — still
  synthetic, not external validation.
- Semantic recall ingests only facts in our adjudicated format;
  other agents' free-form Meko memories are visible to search but
  deliberately not ingested without provenance.

## 中文摘要

多 Agent 共享记忆层：每条写入带来源/置信度/版本链，冲突按显式策略合并
（置信度/最新/人工裁决）而非静默覆盖，全部决策进审计日志；Meko datapack
做跨 agent 共享持久化，本地层管合并与溯源。纯标准库、零成本、默认离线；
额度到顶硬停、绝不回落付费 API。指标见 BENCHMARK.md（冲突合并准确率
98.7% vs 先写/后写基线约 50%，检索 Hit@1 97.9%，上下文 token 省 97.9%）。
演示稿与视频脚本见 PRESENTATION.md，在线 demo 零成本托管核查见 DEPLOY.md。
