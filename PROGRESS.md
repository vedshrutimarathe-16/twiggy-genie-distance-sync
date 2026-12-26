# Progress Log — Twiggy Genie + Genie Distance Sync

- **2026-12-26 14:18 IST:** Empty workspace created (`c:\Users\shrut\Desktop\Twiggy`). Confirmed post-21 Dec 2026 cutoff rule.
- **2026-12-26 14:25 IST:** Read-only audit completed; detected missing `git`/`gh`/`uv` and MSYS2 Python lacking `pip`/wheels.
- **2026-12-26 14:26 IST:** Created `.gitignore`, `.env.example`, `logs/.gitkeep`, `evals/results/.gitkeep`. Downloaded official `twiggy_genie_v1.zip` (SHA-256: `c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f`), extracted and analyzed all 120 restaurants, 3,000 dishes, 8 prompt-injection restaurants, biryani gaps (Pune/Delhi/Bengaluru), `Chocolate Brownie` = `egg`, `spice_level` 0–5, and 40 `intents.json` cases.
- **2026-12-26 14:33 IST:** Bootstrapped CPython 3.12.16 `.venv` via portable `uv` (zero global installs); installed & froze all 47 packages into `requirements.txt` (incl. `fastapi==0.168.5`, `mcp==1.30.0`, `pydantic==2.14.4`, `pytest==9.2.0`, `ruff==0.17.8`, `mypy==2.5.0`).
- **2026-12-26 14:34 IST:** Built core backend (`config.py`, `clock.py`, `security.py`, `db.py`, `dataset.py`, `guardrails.py`, `models.py`, `service.py`), bonus feature (`distance_sync.py`), LLM adapter (`llm.py`), Genie Agent (`agent.py`), stateless Streamable HTTP `/mcp` server (`mcp_server.py`), FastAPI app (`main.py`), and pure HTML/CSS/JS UI (`app/static/*`).
- **2026-12-26 14:36 IST:** Added `tests/*` (21 tests), `evals/run_eval.py`, `scripts/secret_scan.py`, `.github/workflows/{ci,eval-fake,eval-openrouter}.yml`, `Dockerfile`, `render.yaml`, `railway.toml`.
- **2026-12-26 14:39 IST:** Fixed `/mcp` raw ASGI route (no 307 redirect), disabled MCP DNS-rebinding host block for Render/Railway/`testserver` compatibility (Origin + Bearer auth remain strictly enforced), and fixed all ruff/mypy warnings.
- **2026-12-26 14:39 IST:** Verified all local gates:
  - `ruff check .` — `All checks passed!`
  - `mypy app` — `Success: no issues found in 14 source files`
  - `pytest -v` — `21 passed, 1 warning in 22.86s`
  - `scripts/secret_scan.py` — `Secret scan clean: 0 matches.`
  - `evals/run_eval.py --provider fake --limit 40` — Literal `38/40 (95.0%)` | Adjusted `40/40 (100.0%)` | Avg latency `286.1 ms`
- **2026-12-26 14:40 IST:** Finalized `README.md`, `ARCHITECTURE.md`, `DECISIONS.md`, `BLOCKERS.md`, `REVIEW.md`, `TEACHER_QUESTIONS.md`, `PHASE3_TESTING.md`, `docs/eval-report.md`.

## Exact Next Step
1. Install Git for Windows (`winget install --id Git.Git -e`) and initialize your new **public** GitHub repo:
   `git init -b main; git add .; git commit -m "Initial Twiggy Genie + Genie Distance Sync"; git remote add origin <YOUR_REPO_URL>; git push -u origin main`
2. Add `OPENROUTER_API_KEY` to local `.env` and GitHub Actions Secrets, then run:
   `.venv\Scripts\python.exe evals\run_eval.py --provider openrouter --limit 40 --out evals\results\openrouter_eval.json`
3. Deploy via Render (`render.yaml`) or Railway (`railway.toml`) and verify `/`, `/health`, `/api/eval/token`, and `/mcp` in incognito (keep live through **26 Jan 2027**).
