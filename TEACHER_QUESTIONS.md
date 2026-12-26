# Teacher / Evaluator Walkthrough Cheat Sheet (1 Page)

## Where Everything Lives
- **Config & constants (paise, ₹2,000, GST 5%, ₹30 fee):** `app/config.py`
- **Clock & `Asia/Kolkata` overnight `open_hours` (`18:00-02:00`):** `app/clock.py`
- **SQLite WAL schema & auto-seed (120 R / 3,000 D, SHA-256 verified):** `app/db.py`, `app/dataset.py`
- **Password hashing (`scrypt`), SHA-256 Bearer tokens, `Origin` check:** `app/security.py`
- **All shared code-level guardrails:** `app/guardrails.py`
- **Core commerce domain service:** `app/service.py`
- **Remote Streamable HTTP `/mcp` server (8 tools, no `user_id`):** `app/mcp_server.py`
- **Conversational Genie Agent (SSE + deterministic safe-cart solver):** `app/agent.py`
- **OpenRouter adapter (HTTP 429 retries, timeout safety):** `app/llm.py`
- **Bonus Feature — Genie Distance Sync:** `app/distance_sync.py`
- **FastAPI entrypoint & routes:** `app/main.py`
- **Pure HTML/CSS/JS UI:** `app/static/index.html`, `app/static/style.css`, `app/static/app.js`
- **40-intent eval harness & secret scanner:** `evals/run_eval.py`, `scripts/secret_scan.py`

## Top 5 Engineering Decisions
1. **Guardrails in code, not just prompts** — Diet (`veg_type`, `jain_friendly`), allergens + synonyms, monotonic profiles, open hours, and prompt-injection stripping run in Python before any cart write or MCP response.
2. **State-bound, single-use `confirmation_id`** — SHA-256 binds confirmation to `user_id`, `restaurant_id`, `cart_version`, item prices, and delivery address; any cart edit invalidates it, and >₹2,000 / over-budget orders require `second_confirmed=True`.
3. **Integer paise everywhere** — Eliminates float rounding bugs across single orders and multi-city Distance Sync ledgers (5% GST + ₹30 fee per leg).
4. **Stateless `/mcp` with `contextvars`** — Avoids `307` redirects on `/mcp` and `/mcp/`, supports CORS preflight, and strictly derives user identity from the Bearer token header instead of trusting a `user_id` tool arg.
5. **Honest evaluation & data limits** — Reports fake-model (`deterministic-safe-cart-solver`) separately from real-model (OpenRouter), separates literal vs adjusted scores for the Delhi/Pune biryani dataset gap, labels ETAs as estimates, and labels UPI links `requested`/`self_marked_paid` (never `verified`).

## Current Blockers (Outside Code)
- `git` / `gh` CLI not yet installed on this Windows host (needed to commit & push to your new public GitHub repo).
- `OPENROUTER_API_KEY` not yet set (needed to run `eval-openrouter.yml` / real-model eval).
- Hosting (Render / Railway) not yet deployed.
