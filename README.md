# Twiggy Genie + Genie Distance Sync

Original India AI Open Hackathon (AccioJob), Round 2 (**AI Engineer — Build**) submission built cleanly from scratch using the official Twiggy Genie v1 dataset.

> **3-Line Submission Proposal (412 chars):**
> Twiggy Genie is a safe-cart food-ordering AI agent with a stateless Streamable HTTP `/mcp` server (8 typed tools) and **Genie Distance Sync** for multi-city video-call party orders with ETA-estimate alignment and split ledgers (5% GST + ₹30 fee/leg). Built in Python (`FastAPI`, `Pydantic`, official `mcp` SDK, `SQLite` WAL, integer paise) with code-level guardrails and a pure HTML/CSS/JS streaming UI. Next: run the OpenRouter free-tier eval and deploy through 26 Jan 2027.

---

## Feature Status
| Feature | Status | Notes |
| --- | --- | --- |
| Auth & Profile (`scrypt`, SHA-256 Bearer tokens) | DONE | `POST /api/auth/signup`, `/api/auth/login`, `/api/profile` |
| Required Eval Token Contract | DONE | `POST /api/eval/token` -> isolated locked user + `{token}` |
| Dataset Auto-Fetch & Seed (120 R / 3,000 D) | DONE | SHA-256 verified (`c05d33d4...c68f`), IDs `R001`–`R120`, `D0001`–`D3000` |
| Code-Level Guardrails | DONE | Diet fields, allergen synonyms + unknown warning, monotonic profiles, `Asia/Kolkata` `open_hours` incl. `18:00-02:00`, injection stripping (`R007, R023, R041, R058, R077, R096, R111, R118`), >₹2,000 / budget double confirm, state-bound single-use `confirmation_id` |
| Remote Streamable HTTP `/mcp` (8 tools) | DONE | Stateless, no `307` redirect on `/mcp` or `/mcp/`, `401`/`403`/CORS, no `user_id` tool arg |
| Streaming Genie Web UI (pure HTML/CSS/JS) | DONE | SSE chat, tool-call trace, live cart, preview/confirm card, orders tracker |
| Bonus: **Genie Distance Sync** | DONE | Multi-city party links, per-member safety guardrails, ETA-estimate alignment helper, split ledger (5% GST + ₹30 fee/leg), UPI labels (`requested` / `self_marked_paid`), versioned approvals, host confirm gate |
| `pytest`, `ruff`, `mypy`, secret scan | PASS | `21 passed`, `ruff` clean, `mypy` clean, secret scan `0` matches |
| Fake-Model 40-Intent Eval | PASS | Literal `38/40 (95.0%)` \| Adjusted `40/40 (100.0%)` (286.1 ms avg) |
| Real-Model OpenRouter Eval | PENDING | Waiting for user's `OPENROUTER_API_KEY` |
| GitHub Push & Cloud Deployment | PENDING | Local `git`/`gh` not installed yet; configs ready (`Dockerfile`, `render.yaml`, `railway.toml`) |

---

## Quick Start (Local)
```powershell
copy .env.example .env
# Using your Python 3.12 virtual environment:
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000` in your browser.
- **Demo / quick login:** Click **Start Isolated Session** on the landing page (no hardcoded passwords or secrets needed), or sign up with any email/password (min 6 chars).
- **Get an eval token via `curl`:**
```powershell
curl.exe -X POST http://127.0.0.1:8000/api/eval/token -H "Content-Type: application/json" -d "{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\",\"budget\":500}"
```
- **Dataset auto-fetch:** On startup, `app/dataset.py` checks `data/dataset/`, downloads the official zip if absent, verifies SHA-256 (`C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`), strips prompt injections, and idempotently seeds SQLite WAL.

## Verification Commands
```powershell
.venv\Scripts\python.exe scripts\secret_scan.py
.venv\Scripts\ruff.exe check .
.venv\Scripts\mypy.exe app
.venv\Scripts\pytest.exe -v
.venv\Scripts\python.exe evals\run_eval.py --provider fake --limit 40 --out evals\results\fake_eval.json
```

## Evaluation Summary (`docs/eval-report.md`)
- **Fake-model (`deterministic-safe-cart-solver`):** Literal **38/40 (95.0%)** | Adjusted **40/40 (100.0%)** | Avg latency **286.1 ms**. Only literal misses are `#15` (Delhi) and `#29` (Pune), where the dataset contains zero biryani dishes.
- **Real-model (`openrouter/free`):** Not run yet (requires `OPENROUTER_API_KEY` in `.env` or GitHub Actions secret).

## OpenRouter Free-Tier Setup (Do Last)
1. Create a free-tier key at https://openrouter.ai/keys (`$0` cap).
2. Add `OPENROUTER_API_KEY=...`, `LLM_PROVIDER=openrouter`, `OPENROUTER_MODEL=openrouter/free` to local `.env` (never commit `.env` or paste keys in chat).
3. In GitHub → **Settings → Secrets and variables → Actions → New repository secret**, add `OPENROUTER_API_KEY`.
4. Trigger `.github/workflows/eval-openrouter.yml` manually (`workflow_dispatch`).

## Deployment (Target Uptime Through 26 Jan 2027)
- Ready for **Render** (`render.yaml`, Docker runtime, `/health` check) or **Railway** (`railway.toml`).
- Auto-seeds SQLite on startup; set `ALLOWED_ORIGINS` to your deployed HTTPS URL.

## Docs Index
- [ARCHITECTURE.md](ARCHITECTURE.md) — Diagram, data model, guardrails, trade-offs
- [DECISIONS.md](DECISIONS.md) — Architectural decision log
- [REVIEW.md](REVIEW.md) — 5-minute demo script & 22 edge-case matrix
- [TEACHER_QUESTIONS.md](TEACHER_QUESTIONS.md) — 1-page walkthrough cheat sheet
- [PHASE3_TESTING.md](PHASE3_TESTING.md) — Genie Distance Sync test matrix
- [docs/eval-report.md](docs/eval-report.md) — Honest fake vs real eval results
- [BLOCKERS.md](BLOCKERS.md) — External prerequisites (`git`, OpenRouter key, deploy)

## AI Usage Log
- Built collaboratively with Antigravity (Gemini Helium High) as pair-programming engineer from scratch using the official Twiggy Genie v1 dataset and spec. No code was copied from any other entrant's repository. All automated tests, lint, type checks, secret scans, and the 40-intent fake-model eval were executed and verified locally.
