# Phase 3 Testing — Genie Distance Sync

Automated tests live in `tests/test_distance_sync.py`.

| Scenario | Expected Behavior | Status |
| --- | --- | --- |
| HTML/injection in session title or participant nickname | Escaped via `html.escape` + control-char stripping | Covered |
| Guessed or unknown invite code | Returns `404 SYNC_NOT_FOUND` | Covered |
| Expired invite link | Returns `410 SYNC_EXPIRED` | Implemented in `app/distance_sync.py` |
| Multi-city participants (Bengaluru host + Mumbai friend) | Separate delivery addresses, diets, allergens, budgets per leg | Covered |
| Adding dish from another participant's city | Blocked with `400 CITY_MISMATCH` | Covered |
| Per-member diet/allergen violation | Blocked with `400 DIET_VIOLATION` / `ALLERGEN_CONFLICT` | Implemented in `app/distance_sync.py` |
| ETA alignment helper | Computes `max ETA` target and `recommended_delay_minutes` (estimates only) | Covered |
| ETA-aligned restaurant suggestions | Returns open, guardrail-safe restaurants closest to target ETA per city | Covered |
| Split ledger math (integer paise) | Synthetic 5% GST + ₹30 delivery fee per leg; exact integer totals | Covered |
| UPI deep link labeling | Only `requested` or `self_marked_paid` allowed; `verified` rejected (`422`) | Covered |
| Approval invalidation on edit | Adding/editing items bumps `version` and resets all approvals | Covered |
| Host-only preview & placement gate | Non-host gets `403 HOST_ONLY`; incomplete approvals return `409` | Covered |
| >₹2,000 grand total double confirmation | Sets `requires_double_confirm=True`; requires `second_confirmed=True` | Implemented in `app/distance_sync.py` |
| Zero-item member visibility | Listed in `zero_item_members` | Implemented in `app/distance_sync.py` |
| Member leave | Removes participant leg, bumps version, resets approvals | Implemented in `app/distance_sync.py` |
