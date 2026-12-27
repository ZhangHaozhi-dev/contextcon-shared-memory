# HackerEarth 提交文案草稿 — Shared Memory with Provenance

> 状态：草稿，**未提交**；HackerEarth 已报名 Registered（2026-12-19，
> GitHub ZhangHaozhi-dev，Work experience 1 year Ethan 选定，证据
> evidence/registered-20261219.md）。下表按官方页
> https://www.hackerearth.com/lp/challenges/contextcon （2026-12-18 核）
> 预备，提交前打开提交入口逐项对表单原文。
> 主题：**07 Best auditability — "Show Your Work"**（官方八主题之一，
> 要求能答 "why did the agent do that?"）。截止 2027-01-17 23:59 PT
> = 2027-01-18 15:59 北京时间，预留至少 1 天缓冲。
> 评审：Use of Meko 30% · Impact 25% · Technical 20% · Innovation 15% ·
> Presentation 10%。奖金 $10,000（大奖 $4,000 / $2,500 / $1,500 /
> Best use of shared memory $1,000 / People's choice $1,000）。
> 资格：全球 18+，单人或 1–4 人队，免费，须用 Meko 作 context layer。

## Project title

Shared Memory with Provenance — multi-agent memory that can show its work

## One-liner

Agents that share memory also share each other's mistakes. Every write
here carries provenance (agent, source, confidence), conflicts merge by
an explicit strategy instead of silently overwriting, and every decision
— including rejections — is in an audit log, on top of a Meko datapack.

## Links

- GitHub repository (public, MIT):
  https://github.com/ZhangHaozhi-dev/contextcon-shared-memory
- Live demo (static port, no key, no cost):
  https://zhanghaozhi-dev.github.io/contextcon-shared-memory/
- Demo video (<5 min, subtitled, synthesized voice-over disclosed):
  https://youtu.be/vwM5r0SBsq8

## Description（可直接粘贴，提交前按表单字数限制裁剪）

Problem: in a multi-agent system, one agent's rumour silently overwrites
another's verified fact, and afterwards nobody can answer "why do we
believe this?" Shared memory without governance is shared amnesia about
sources.

What we built: a shared-memory layer where (1) every write carries
agent + source + confidence + version chain; (2) same-key conflicts are
merged by an explicit strategy — confidence (higher wins, ties to newer),
latest, or a manual queue a human resolves — never silently overwritten;
(3) corroboration (same value, another agent) is recorded as agreement,
not a conflict; (4) retrieval is field-weighted token overlap weighted by
confidence; (5) a BudgetGuard hard-stops at the free/local token ceiling
with zero paid fallbacks, by construction.

How Meko is used: Meko is the shared persistence layer underneath — the
datapack other agents connect to. `shared_memory/meko.py` implements the
official Datapack REST API (health, datapack list/create/describe,
memory promotion, ensure-datapack reuse-or-create) with bearer-token auth +
mandatory User-Agent, tested offline against a fake transport (auth
headers, HTTP 402 free-tier ceiling → hard stop, error messages that
never leak the key, URL-quoted ids, degrade-to-local on any failure).
MCP memory add/search 已接通并实测（2026-12-19，Meko MCP v3.2.4，
49 tools，probe 写入后语义检索命中）；本地写入经 MekoBackedMemory write-through 同步至 Meko（仅裁决后事实同步，拒绝/排队写永不同步为事实；失败/402 本地排队 flush_pending 幂等补发；离线 fake-transport S1–S3 PASS；真连 write-through 2026-12-27 实测：裁决事实经 MCP memory_add 同步并被 memory_search 检索命中，拒绝写 skipped_rejected，免费 key 未触发 402）。

Measured (seeded, synthetic, offline, reproducible with
`python3 benchmark.py`; full methodology in BENCHMARK.md):
conflict-merge accuracy 98.7% (confidence) vs 49.8% last-writer-wins /
50.2% first-writer on 1,000 true-vs-false collisions with noisy
confidence; 100% conflict detection, provenance completeness and audit
coverage; 0/200 corroboration false conflicts; retrieval Hit@1 97.9%,
Recall@5 79.2%, MRR 0.990 (240 entries with distractors); synonym-query
Hit@1 8.3% — the token-overlap limit Meko semantic search closes,
reported not hidden; context tokens per query ~5,958 → ~127 (−97.9%).

Zero cost: pure Python standard library, no install, no network and no
API key needed to run the demo, 65 tests or benchmark; the Meko key
(if present) is read from env/0600 file, never printed or logged, and
the free-tier ceiling stops work instead of paying.

## 提交前核对清单

- [x] HackerEarth 报名完成 Registered（2026-12-19，证据 evidence/registered-20261219.md）；打开提交入口核表单
      字段/字数/附件/主题选择项原文，回填本草稿
- [x] Meko MCP memory add/search 接通并实测（2026-12-19 live probe 命中）
- [x] 演示视频 <5 分钟已公开（配音版 4:30.4，合成配音已披露，
      https://youtu.be/vwM5r0SBsq8 ，证据
      evidence/video-voiced-published-20261219.md），画面无密钥、
      无个人信息；静音版链接仅作历史，勿填表单
- [ ] 仓库公开、README 链接与 live demo 无痕可打开（2026-12-18 已验
      HTTP 200；提交前复验，本地改动须先同步远端 head）
- [ ] Ethan 本人确认后才提交；领奖渠道/KYC/税表以官方通知为准预备
