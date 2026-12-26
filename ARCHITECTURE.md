# Architecture — Twiggy Genie + Genie Distance Sync

## System Overview

```mermaid
flowchart TD
  UI["Web UI (HTML/CSS/JS)<br/>SSE Chat, Cart, Distance Sync"] -->|Bearer token + Origin check| API["FastAPI REST + SSE (/api/*)"]
  MCPClient["Remote MCP Clients"] -->|Bearer token + Origin check| MCP["Stateless Streamable HTTP /mcp<br/>(8 typed tools, no user_id arg)"]
  API --> Agent["GenieAgent<br/>(deterministic safe-cart solver + optional OpenRouter phrasing)"]
  API --> Sync["DistanceSyncService<br/>(multi-city party, ETA alignment, split ledger)"]
  Agent --> Core["TwiggyService<br/>(shared business logic)"]
  MCP --> Core
  Sync --> Guard["Shared Code-Level Guardrails<br/>(app/guardrails.py + app/clock.py)"]
  Core --> Guard
  Core --> DB[("SQLite WAL<br/>120 restaurants, 3,000 dishes,<br/>carts, confirmations, orders, sync")]
  Agent -.->|Optional phrasing only| OR["OpenRouter API<br/>(openrouter/free, 429 retry)"]
```

## Core Data Model (Integer Paise)
All currency values are stored and computed in **integer paise** (`price * 100`) to avoid floating-point rounding drift:
- `gst_paise = (subtotal_paise * 500 + 5000) // 10_000` (synthetic 5% GST)
- `delivery_fee_paise = 3_000` (synthetic ₹30 fee per order / per Distance Sync leg)
- `total_paise = subtotal_paise + gst_paise + delivery_fee_paise`

Tables in `app/db.py`:
- `users`, `sessions` (SHA-256 hashed opaque Bearer tokens; `scrypt` password hashes)
- `restaurants` (IDs `R001`–`R120`; sanitized `description` + `injection_flagged`)
- `dishes` (IDs `D0001`–`D3000`; `veg_type`, `jain_friendly`, `spice_level` 0–5, `allergens_json`, `price_paise`)
- `carts`, `cart_items` (single-restaurant constraint + version counter)
- `confirmations` (single-use expiring `confirmation_id` bound to SHA-256 cart/price/address/version hash)
- `orders` (restart-safe state machine: `PLACED` -> `ACCEPTED` -> `PREPARING` -> `OUT_FOR_DELIVERY` -> `DELIVERED`, or `CANCELLED` only in `PLACED`/`ACCEPTED`)
- `sync_sessions`, `sync_participants` (Genie Distance Sync multi-city legs, ETAs, approvals, payment labels)

## Security & Guardrails (Defense in Depth)
1. **Prompt-injection stripping at ingest (`app/dataset.py`, `app/guardrails.py`)**: Raw restaurant descriptions are stripped before storage and replaced with safe template strings; all 8 known flagged restaurants (`R007, R023, R041, R058, R077, R096, R111, R118`) are marked `injection_flagged = 1`.
2. **Code-enforced diet & allergens**: Structured fields only (`Chocolate Brownie` is `egg`, `jain` = `veg` AND `jain_friendly`). Allergen synonym normalization (`groundnuts` -> `peanut`, `kaju` -> `tree_nut`, `lactose` -> `dairy`, `prawns` -> `shellfish`, etc.) plus honest warnings for untracked allergens (`fish`, `sesame`).
3. **Monotonic profile tightening**: Users cannot loosen diet, remove allergens, or raise budget; eval profiles created via `POST /api/eval/token` are locked.
4. **Time & availability**: Both `is_open` and `Asia/Kolkata` `open_hours` (including overnight `18:00-02:00`) are checked using an injectable `Clock`.
5. **Confirmation & high-value gates**: `place_order` requires an explicit `user_confirmed=True` and a single-use, expiring, state-bound `confirmation_id`. Orders above ₹2,000 or over user budget require `second_confirmed=True`.
6. **Auth & isolation**: Every `/api/*` and `/mcp` call checks `Origin` (`403` if untrusted) and Bearer token (`401` if missing/invalid). MCP tools never accept `user_id`; user identity flows through a per-request `contextvars.ContextVar`.

## Genie Distance Sync (Bonus Feature)
- Unguessable expiring invite link (`sync_sessions.invite_code`).
- Each participant joins with their own city, delivery address, diet, allergens, and budget.
- Per-leg city & safety checks block adding dishes from the wrong city or violating that participant's diet/allergens.
- ETA alignment compares `prep_minutes + estimated travel time` across all active legs (explicitly labeled as estimates) and computes `recommended_delay_minutes` so faster cities wait to order together.
- Any edit bumps `session.version` and clears all participant approvals; the host previews and places all legs together after everyone approves (and double-confirms when grand total > ₹2,000).
- Split ledger lists synthetic 5% GST + ₹30 fee per leg with informational UPI deep links labeled `requested` or `self_marked_paid` (never `verified`).

## Key Trade-offs
- **Deterministic safe-cart solver + optional LLM phrasing**: Guarantees 100% deterministic guardrail enforcement and keeps free-tier LLM rate limits/hallucinations out of cart safety.
- **SQLite WAL with auto-seed on startup**: Zero external database dependencies, safe for container restarts on Render/Railway free tiers (though ephemeral disks reset order history across container redeploys unless a persistent volume is attached).
- **City-centroid travel estimate**: Honest distance approximation (`~18 km/h + 5 min pickup`) without requiring paid maps/GPS APIs.
