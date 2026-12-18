# Online demo: zero-cost hosting verification

Checked 2026-12-18 against official docs. **Update (2026-12-18 audit):
deployed** — GitHub Pages serves `docs/` at
https://zhanghaozhi-dev.github.io/contextcon-shared-memory/ (HTTP 200,
verified unauthenticated). The options audit below is kept as the
record of why this host was chosen. ContextCon's required submission is a <5-minute video +
public GitHub repo (docs optional); an online demo is a presentation
bonus, so it must cost $0 and must never expose the Meko API key.

The demo asset already exists: `docs/index.html` — a self-contained
static port of `demo.py` (same merge semantics, clickable steps,
copy-full-output button, no server, no key, synthetic data only).

## Options verified

| Option | $0? | Runs | Key constraints (official docs) | Verdict |
|---|---|---|---|---|
| **GitHub Pages** | Yes, on GitHub Free for **public** repos | Static only | Site ≤1 GB, soft 100 GB/month bandwidth, soft 10 builds/hour; not for online-business/e-commerce hosting | **推荐** — public repo is already a submission requirement, so zero new accounts; `docs/` folder publishes as-is |
| Streamlit Community Cloud | Yes, free, no paid tier | Python (Streamlit app from GitHub) | Needs GitHub admin on the repo; ~0.078–2 CPU, 690 MB–2.7 GB RAM (docs figures dated Feb 2024, may change); sleeps after 12 h without traffic, visitor wakes it (re-verify at deploy time); US hosting; secrets kept server-side in app settings | Best if a *live Python* demo is wanted later; sleep/wake delay in front of judges is the risk |
| Cloudflare Pages | Yes, Free plan | Static (+ Functions on Workers Free quota) | 500 builds/month, 20,000 files/site, 25 MiB/file; static-asset requests free and unlimited | Fine technically, but needs a new Cloudflare account for no gain over Pages here |
| Hugging Face Spaces | Static Spaces free for everyone; **Gradio/Docker Spaces now require a paid plan** (PRO personal / Team org) even though CPU Basic hardware itself is listed FREE | Static free; compute paid-plan-gated | Free-hardware Spaces sleep when unused | Static-only at $0 — same as GitHub Pages but with a new account; Python demo here would **not** be zero-cost anymore |

Sources (official):
- GitHub Pages limits: https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits
- Hugging Face Spaces overview: https://huggingface.co/docs/hub/spaces-overview
- Streamlit Community Cloud status/limits: https://docs.streamlit.io/deploy/streamlit-community-cloud/status
- Streamlit secrets management: https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management
- Cloudflare Pages limits: https://developers.cloudflare.com/pages/platform/limits

## Recommendation

**GitHub Pages from the public submission repo's `docs/` folder （推荐）.**
Rationale: the repo must be public anyway; Pages on a public repo is
free on GitHub Free; the static demo needs no server, no secrets, no
sleep/wake; limits (1 GB / 100 GB soft) are orders of magnitude above
a single HTML file. Streamlit is the fallback only if judges must run
the actual Python — and then the Meko key goes in Streamlit's
server-side secrets, never in the repo or client code.

## Security rules (any option)

- The Meko API key never ships to the browser: no key in static files,
  JS, repo, or page source. Static demo = local semantics only.
- Demo data is synthetic (the deadline scenario); no real user data.
- Before publishing the repo: confirm `.gitignore` covers `.secrets/`
  (it does), `git status` shows no secret files, and grep the tree for
  key-shaped strings.
- No paid tier, no card, no trial that converts: if a flow asks for
  payment details, stop — that option is disqualified.

## Deploy steps (executed; kept for re-deploy/verification)

1. Create the public GitHub repo; push this directory (secrets excluded
   by `.gitignore`; verify with `git ls-files | grep -i secret` → empty).
2. Repo Settings → Pages → deploy from branch, folder `/docs`.
3. Wait for the Pages URL, open it, click through steps 1–4, confirm
   the conflict rejection renders and Copy works.
4. Add the live URL to README + submission form; re-check the link
   from a logged-out browser before submitting.
