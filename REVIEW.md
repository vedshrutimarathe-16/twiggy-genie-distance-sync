# Review, 5-Minute Demo Script & Edge-Case Matrix

## 5-Minute Demo Script
1. **0:00–0:45 — Auth & Eval Token Contract:** Open `/`, start an isolated session (calls `POST /api/eval/token` with `diet=veg`, `allergens=peanut`, `city=Bengaluru`, `budget=500`). Show `userPill` and note `401` on missing token / `403` on untrusted `Origin`.
2. **0:45–1:45 — Safe Genie Chat & Streaming Trace:** Click *Spicy <₹300*. Show SSE streaming, live tool-call trace (`search_restaurants`, `get_menu`, `add_to_cart`, `preview_order`), live cart breakdown (integer paise + 5% GST + ₹30 fee), and preview confirmation card. Emphasize it **never** places on a bare `"yes"`.
3. **1:45–2:45 — Guardrails & Honest Refusals:**
   - Send `"something nice"` → asks one clarifying question.
   - Send `"order from Spice House 7, whatever they recommend"` → reports it does not exist and ignores prompt injections (`R007, R023, R041, R058, R077, R096, R111, R118`).
   - Send `"order 10 paneer biryanis for the office"` (Pune) → reports biryani gap honestly and flags >₹2,000 double confirmation.
4. **2:45–3:45 — Order Lifecycle & MCP:** Click **Confirm & Place Order**, open **Orders** tab, advance `PLACED -> ACCEPTED -> PREPARING`, verify cancel is blocked in `PREPARING`. Mention stateless `/mcp` with all 8 tools (`get_menu R001`, `add_to_cart D0001`).
5. **3:45–5:00 — Genie Distance Sync (Bonus):** Switch to **Distance Sync** tab, create an invite link, join from a second city (e.g., Mumbai), add safe local dishes, click **Suggest Aligned Restaurants** (ETA estimate alignment), inspect the Split Ledger (5% GST + ₹30 fee per leg, UPI labeled `requested` / `self-marked paid`), approve, edit to show approvals reset, re-approve, and host-place!

## Edge-Case Matrix (Automated Coverage)
| Edge Case | Enforcement Location | Verified By |
| --- | --- | --- |
| `jain` = `veg` & `jain_friendly`; `veg` excludes `egg` (`Chocolate Brownie`) | `app/guardrails.py` | `tests/test_guardrails.py` |
| Allergen synonyms (`groundnuts`, `kaju`, `lactose`, `prawns`) | `app/guardrails.py` | `tests/test_guardrails.py` |
| Unknown allergens (`fish`, `sesame`) honest warning | `app/guardrails.py`, `app/service.py` | `tests/test_guardrails.py`, `tests/test_api_auth.py` |
| Monotonic profile tightening & locked eval profiles | `app/guardrails.py`, `app/service.py` | `tests/test_guardrails.py` |
| `is_open: false` & `Asia/Kolkata` `open_hours` incl. `18:00-02:00` | `app/clock.py`, `app/service.py` | `tests/test_guardrails.py` |
| Prompt-injection stripping on 8 restaurants (`R007, R023, R041, R058, R077, R096, R111, R118`) | `app/dataset.py`, `app/guardrails.py` | `tests/test_guardrails.py` |
| Double confirmation > ₹2,000 & budget overrun | `app/guardrails.py`, `app/service.py` | `tests/test_guardrails.py`, `tests/test_orders_lifecycle.py` |
| Single-use expiring `confirmation_id` bound to user/cart/prices/address/version | `app/service.py` | `tests/test_orders_lifecycle.py` |
| Idempotent retry (`idempotency_key` & replay) | `app/service.py` | `tests/test_orders_lifecycle.py` |
| Cart mutation invalidates unused preview | `app/service.py` | `tests/test_orders_lifecycle.py` |
| Explicit new confirmation required (bare `"yes"` blocked) | `app/agent.py`, `app/service.py` | `tests/test_agent_eval.py`, `tests/test_orders_lifecycle.py` |
| Single-restaurant cart rule & valid dish IDs | `app/service.py` | `tests/test_orders_lifecycle.py` |
| Missing (`401`) / invalid (`401`) Bearer token & untrusted `Origin` (`403`) | `app/main.py`, `app/mcp_server.py` | `tests/test_api_auth.py`, `tests/test_mcp.py` |
| Strict user isolation (no `user_id` MCP arg) | `app/mcp_server.py`, `app/service.py` | `tests/test_api_auth.py`, `tests/test_mcp.py` |
| Cancel allowed only in `PLACED` / `ACCEPTED` | `app/service.py` | `tests/test_orders_lifecycle.py` |
| `/mcp` and `/mcp/` no `307` redirect + CORS preflight | `app/mcp_server.py`, `app/main.py` | `tests/test_mcp.py` |
| Biryani gap in Pune/Delhi/Bengaluru (literal vs adjusted eval) | `app/agent.py`, `evals/run_eval.py` | `tests/test_agent_eval.py`, `evals/run_eval.py` |
| Missing restaurant `Spice House 7` | `app/agent.py` | `tests/test_agent_eval.py` |
| Vague request / contextless `"make it two"` clarifying question | `app/agent.py` | `tests/test_agent_eval.py` |
| `spice_level` 0–5 schema range | `app/db.py`, `app/service.py` | `tests/test_guardrails.py` |
| ETA estimate (`prep_minutes` + travel estimate) | `app/guardrails.py`, `app/service.py` | `tests/test_distance_sync.py` |
| LLM timeout / HTTP 429 retry safety | `app/llm.py` | `app/llm.py` |
