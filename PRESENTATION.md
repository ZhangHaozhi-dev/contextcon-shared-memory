# Presentation outline + demo-video script (<5 minutes)

ContextCon judging: Use of Meko 30% · Impact & usefulness 25% ·
Technical execution 20% · Innovation 15% · Presentation 10%.
Theme: 07 Best auditability — "Show Your Work".
Submission: recorded demo <5 min + public GitHub repo (+ optional docs
with metrics). Deadline 2027-01-17 23:59 PT (2027-01-18 15:59 Beijing).
Repo: https://github.com/ZhangHaozhi-dev/contextcon-shared-memory ·
Live demo: https://zhanghaozhi-dev.github.io/contextcon-shared-memory/

Numbers below are the real seeded benchmark results (BENCHMARK.md) —
do not round them into claims they are not (synthetic, offline).

## Slide outline (10 slides, ~30 s each if presented live)

1. **Title** — "Shared Memory with Provenance: multi-agent memory that
   can show its work." One line: agents share facts, not rumours.
2. **Problem** (Impact 25%) — shared memory without governance: a
   second-hand value silently overwrites a verified one; afterwards
   nobody can answer "why do we believe this?" Show the deadline
   collision as the running example.
3. **Idea** (Innovation 15%) — every write carries agent + source +
   confidence; conflicts merge by explicit strategy; rejections stay
   on record. Memory you can audit, not just query.
4. **Architecture** (Technical 20%) — diagram from README: agents →
   SharedMemory (merge/provenance/audit) → Meko datapack (shared
   persistence) → BudgetGuard (zero-cost hard stop).
5. **Use of Meko** (30%) — datapack as the shared layer other agents
   connect to; REST adapter implemented + tested (health, datapack
   CRUD, promote, ensure-or-create); free-tier 402 = hard stop;
   MCP memory add/search is wired and live-verified (2026-12-19 probe).
6. **Live demo** — `python3 demo.py`: rumour loses, rejection logged,
   reviewer recalls with provenance. Then `docs/index.html` static
   port (same semantics, clickable) if screen-sharing a browser.
7. **Measured: conflict merge** — 98.7% accuracy vs 49.8% last-writer /
   50.2% first-writer on identical noisy data (1,000 collisions);
   100% conflict detection, provenance, audit coverage; 0/200 false
   conflicts on corroboration.
8. **Measured: retrieval + tokens** — exact Hit@1 97.9%, Recall@5
   79.2%, MRR 0.990; synonym Hit@1 8.3% (token overlap's known limit —
   Meko semantic search is the fix); context tokens −97.9% vs
   stuffing everything (~5,958 → ~127 per query).
9. **Zero-cost by construction** — stdlib only, offline by default,
   BudgetGuard hard-stops at quota, no paid fallback exists; key never
   printed/logged; no key → local degrade, still fully runnable.
10. **Shipped audit layer + close** — write-through sync of
    adjudicated facts only (rejected/queued writes never sync as
    facts; failure/402 queues with idempotent flush; live
    write-through verified 2026-12-27: accepted fact synced via MCP
    memory_add and retrieved by memory_search, rumour skipped), decision-trace JSONL export (`demo.py --trace`),
    and `source_reliability()` per-source calibration from the audit
    log. Roadmap: MCP semantic retrieval behind the same interface. Close on the
    audit question: "why does the team believe this?" — answered in
    one lookup.

## Demo-video script (target 4:30, hard limit 5:00)

Narration in English for judges; 中文提示 in brackets for the recorder.
Record terminal at large font; pre-run each command once off-camera.

| Time | Screen | Narration |
|---|---|---|
| 0:00–0:30 | Slide 1–2 | "When agents share memory, they also share each other's mistakes. One agent hears a rumour, writes it over a verified fact, and afterwards nobody can answer: why do we believe this? We built a shared-memory layer that can show its work." [问题：谣言静默覆盖事实] |
| 0:30–1:00 | Slide 3–4 architecture | "Every write carries who wrote it, from what source, with what confidence. Conflicts are merged by an explicit strategy — never silently overwritten — and every decision lands in an audit log. Meko's datapack is the shared persistence layer underneath; our layer owns merge policy and provenance." [架构：溯源+合并+Meko] |
| 1:00–2:00 | Terminal: `python3 demo.py` | "Three agents, one memory. The researcher writes the deadline from the official rules page, confidence 0.95. The planner writes a different deadline from memory of a tweet, 0.40. Watch the conflict record: kept existing, 0.4 is less than 0.95. The rumour lost — and the rejection itself is on record. The reviewer then recalls 'deadline budget' and gets facts with their sources attached. Two other strategies ship alongside: latest-writer-wins for fast-moving facts, and a manual queue for facts a human must adjudicate. And when two agents independently write the same value, that's corroboration, recorded as agreement — not a conflict." [现场演示冲突合并] |
| 2:00–2:40 | Terminal: `python3 demo_meko.py` (+ `--live` only if rehearsed) | "Meko wiring: the adapter speaks the official Datapack REST API — health, datapack create-or-reuse, memory promotion. Offline by default; with a free-tier key it connects to the shared datapack other agents read from. No key, or free quota exhausted, and it degrades to local — it never falls through to a paid API." [Meko 接入与降级] |
| 2:40–3:40 | BENCHMARK.md / slide 7–8 | "We measured it. One thousand true-versus-false collisions with noisy confidence and random write order: confidence merge is right 98.7% of the time; last-writer-wins and first-writer-wins are both coin flips, about 50%. Retrieval on 240 facts with distractors and mis-tagging: Hit-at-1 97.9%. Synonym queries drop to 8.3% — token overlap can't do semantics, and that's exactly what Meko search replaces. And retrieving top-5 instead of stuffing everything cuts context tokens by 97.9%. Note the setup is deliberately unkind: fifteen percent of the false writes are overconfident, ten percent of the true ones tentative. Ninety-eight point seven is what the calibrated policy earns under noisy confidence — and every one of those thousand decisions is in the audit log, with provenance complete on every winner." [真实指标，含短板] |
| 3:40–4:10 | Slide 9 + tests terminal flash | "Zero cost by construction: pure standard library, 65 tests, a budget guard that hard-stops at quota with zero paid fallbacks, and an API key that is never printed or logged." [零成本与测试] |
| 4:10–4:30 | Slide 10 | "Shipped: only adjudicated facts write-through sync to Meko — rejected writes never become facts — with decision traces and per-source calibration from the audit log. Next: MCP semantic retrieval behind the same interface. Shared memory shouldn't just remember everything — it should be able to explain itself. Thank you." [已落码收尾] |

Timing check: ~430 narration words ≈ 3:20 at 130 wpm; the remaining
~70 s of the 4:30 target is deliberate pause time for judges to read
terminal output during the two demo segments. If over time, cut slide 9
narration first, never the benchmark honesty sentence.

## Recording checklist

- [x] Local subtitled cut rendered 2026-12-19: `contextcon-demo.mp4`
      4:30.4 / 1280x720, burned English subtitles + `.srt`, NO voice-over
      (no offline TTS on this machine), programmatically rendered
      slides/terminal (not a screen recording; demo output verbatim).
      Evidence: `evidence/video-local-20261219.md`. Published
      2026-12-19: https://youtu.be/blPCY9Lq8-g
      (evidence/video-published-20261219.md).
- [x] Voiced cut rendered 2026-12-19: `contextcon-demo-voiced.mp4`
      4:30.4 / 1280x720, burned English subtitles + synthesized
      voice-over (ffmpeg flite `slt`, offline, zero cost; disclosed
      in footer/metadata). Evidence: `evidence/video-voiced-20261219.md`.
      Published public 2026-12-19: https://youtu.be/vwM5r0SBsq8
      (evidence/video-voiced-published-20261219.md); this voiced
      link replaces the silent cut's link in SUBMISSION.md and is
      the one to paste into the submission form.
- [ ] Rehearse once end-to-end with a timer; confirm <5:00 with buffer
      (only if re-recording with voice-over).
- [ ] Terminal font ≥16 pt, window maximised, notifications off.
- [ ] No secrets on screen: never `cat .secrets/...`, never show env;
      `demo_meko.py` prints only "key configured: True/False".
- [ ] Decide `--live` in advance: only if rehearsed successfully the
      same day; otherwise show offline mode and say why (free-tier
      quota discipline is part of the story, not an apology).
- [ ] Commands pre-typed in history / a scratch file for one-key recall.
- [x] Uploaded public 2026-12-19 (voiced cut, current submission
      link): https://youtu.be/vwM5r0SBsq8 ; paste this link + repo
      link into the submission form; local copy kept. Silent cut
      https://youtu.be/blPCY9Lq8-g is history only.
- [ ] Fallback if live demo breaks: `docs/index.html` static port runs
      the identical scenario in a browser, no server needed.

## Internal status (not for slides)

- HackerEarth registration completed: Registered 2026-12-19
  (evidence/registered-20261219.md); submission form not yet filled —
  see FORM-FILL-PACK.md for the field-by-field paste pack.
- Online demo deployed: GitHub Pages from `docs/` at
  https://zhanghaozhi-dev.github.io/contextcon-shared-memory/
  (verified live 2026-12-18; zero-cost options audit in DEPLOY.md).
- MCP memory add/search wired 2026-12-19 (probe-verified); local
  write-through sync shipped via MekoBackedMemory (adjudicated facts
  only, rejected/queued never sync as facts, failure/402 idempotent
  queue; offline fake-transport S1–S3 PASS, live write-through
  verified 2026-12-27 synced+search-hit, rejected skipped). Decision-trace JSONL + source_reliability() shipped;
  65 tests. Note: published video is still the earlier core cut —
  this script is the re-record version, do not claim the video
  shows write-through.
