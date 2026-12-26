"""Core Twiggy Genie domain service shared by REST API, MCP tools, and Genie Agent."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from app.clock import Clock, restaurant_availability
from app.config import Settings
from app.db import Database
from app.guardrails import (
    CANCELLABLE_STATUSES,
    ORDER_TRANSITIONS,
    compute_bill_paise,
    compute_cart_state_hash,
    dish_conflicts_allergens,
    dish_satisfies_diet,
    double_confirmation_reasons,
    enforce_monotonic_profile,
    estimate_travel_minutes,
    format_rupees,
    normalize_allergens,
    normalize_diet,
    rupees_to_paise,
    sanitize_display_text,
    unknown_allergen_warning,
)
from app.security import generate_bearer_token, hash_password, hash_token, verify_password


class ServiceError(Exception):
    """Domain error mapped cleanly to HTTP status codes or MCP error payloads."""

    def __init__(self, message: str, status_code: int = 400, code: str = "BAD_REQUEST") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class TwiggyService:
    """All authenticated Twiggy Genie operations with code-level guardrails."""

    def __init__(self, db: Database, settings: Settings, clock: Clock | None = None) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock or (
            Clock.fixed(settings.fixed_now_iso) if settings.fixed_now_iso else Clock()
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_user(row: Any) -> dict[str, Any]:
        allergens = json.loads(row["allergens_json"])
        budget_paise = row["default_budget_paise"]
        return {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"],
            "address": row["address"],
            "city": row["city"],
            "diet": row["diet"],
            "allergens": allergens,
            "default_budget_paise": budget_paise,
            "budget": (budget_paise // 100) if budget_paise is not None else None,
            "is_eval_locked": bool(row["is_eval_locked"]),
            "created_at": row["created_at"],
        }

    def _issue_session(self, conn: Any, user_id: str) -> str:
        token, token_hash = generate_bearer_token()
        now = self.clock.now_utc()
        expires = now + timedelta(seconds=self.settings.session_ttl_seconds)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, now.isoformat(), expires.isoformat()),
        )
        return token

    def _get_restaurant_row(self, conn: Any, restaurant_id: str) -> Any:
        row = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if row is None:
            raise ServiceError(f"Restaurant {restaurant_id!r} not found.", 404, "NOT_FOUND")
        return row

    def _get_dish_row(self, conn: Any, dish_id: str) -> Any:
        row = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        if row is None:
            raise ServiceError(f"Dish {dish_id!r} not found.", 404, "NOT_FOUND")
        return row

    def _serialize_restaurant(self, row: Any, user_city: str | None = None) -> dict[str, Any]:
        open_now, closed_reason = restaurant_availability(
            bool(row["is_open"]), str(row["open_hours"]), self.clock
        )
        travel = estimate_travel_minutes(
            float(row["lat"]), float(row["lng"]), user_city or str(row["city"])
        )
        return {
            "id": row["id"],
            "name": row["name"],
            "city": row["city"],
            "cuisine": row["cuisine"],
            # Always clean, sanitized description only.
            "description": row["description"],
            "injection_stripped": bool(row["injection_flagged"]),
            "lat": row["lat"],
            "lng": row["lng"],
            "rating": row["rating"],
            "open_hours": row["open_hours"],
            "is_open": bool(row["is_open"]),
            "is_orderable_now": open_now,
            "closed_reason": closed_reason,
            "price_band": row["price_band"],
            "travel_minutes_estimate": travel,
            "eta_label": "estimate",
        }

    def _serialize_dish(
        self, row: Any, rest_row: Any, user_city: str | None = None
    ) -> dict[str, Any]:
        travel = estimate_travel_minutes(
            float(rest_row["lat"]), float(rest_row["lng"]), user_city or str(rest_row["city"])
        )
        prep = int(row["prep_minutes"])
        price_paise = int(row["price_paise"])
        return {
            "id": row["id"],
            "restaurant_id": row["restaurant_id"],
            "name": row["name"],
            "veg_type": row["veg_type"],
            "jain_friendly": bool(row["jain_friendly"]),
            "spice_level": int(row["spice_level"]),
            "allergens": json.loads(row["allergens_json"]),
            "price_paise": price_paise,
            "price": price_paise // 100 if price_paise % 100 == 0 else price_paise / 100,
            "price_display": format_rupees(price_paise),
            "prep_minutes": prep,
            "travel_minutes_estimate": travel,
            "eta_minutes_estimate": prep + travel,
            "rating": row["rating"],
        }

    # ------------------------------------------------------------------
    # Auth & Profile
    # ------------------------------------------------------------------
    def signup(
        self,
        email: str,
        password: str,
        name: str = "Twiggy User",
        city: str = "Bengaluru",
        address: str = "MG Road, Central",
        diet: str = "veg",
        allergens: list[str] | None = None,
        budget: int | None = None,
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        if "@" not in norm_email or "." not in norm_email.split("@")[-1]:
            raise ServiceError("Please provide a valid email address.", 400, "INVALID_EMAIL")
        norm_diet = normalize_diet(diet)
        known_allergens, unknown_allergens = normalize_allergens(allergens)
        budget_paise = rupees_to_paise(budget) if budget is not None else None
        try:
            pw_hash = hash_password(password)
        except ValueError as exc:
            raise ServiceError(str(exc), 400, "WEAK_PASSWORD") from exc

        user_id = f"usr_{secrets.token_hex(8)}"
        now_iso = self.clock.now_iso()
        warnings = []
        unk_warn = unknown_allergen_warning(unknown_allergens)
        if unk_warn:
            warnings.append(unk_warn)

        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing is not None:
                raise ServiceError("Email is already registered.", 409, "EMAIL_EXISTS")
            conn.execute(
                """
                INSERT INTO users
                    (id, email, name, password_hash, address, city, diet, allergens_json, default_budget_paise, is_eval_locked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    user_id,
                    norm_email,
                    sanitize_display_text(name, 80) or "Twiggy User",
                    pw_hash,
                    sanitize_display_text(address, 200) or "MG Road, Central",
                    sanitize_display_text(city, 60) or "Bengaluru",
                    norm_diet,
                    json.dumps(known_allergens),
                    budget_paise,
                    now_iso,
                ),
            )
            token = self._issue_session(conn, user_id)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

        return {"token": token, "user": self._row_to_user(row), "warnings": warnings}

    def login(self, email: str, password: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row is None or not verify_password(password, str(row["password_hash"])):
                raise ServiceError("Invalid email or password.", 401, "INVALID_CREDENTIALS")
            token = self._issue_session(conn, str(row["id"]))
        return {"token": token, "user": self._row_to_user(row)}

    def create_eval_token(
        self,
        diet: str = "veg",
        allergens: list[str] | None = None,
        city: str = "Bengaluru",
        budget: int | None = None,
    ) -> dict[str, Any]:
        """Required contract: POST /api/eval/token -> isolated locked user + opaque Bearer token."""
        try:
            norm_diet = normalize_diet(diet)
        except ValueError as exc:
            raise ServiceError(str(exc), 400, "INVALID_DIET") from exc

        known_allergens, unknown_allergens = normalize_allergens(allergens)
        budget_paise = rupees_to_paise(budget) if budget is not None else None
        user_id = f"eval_{secrets.token_hex(8)}"
        email = f"{user_id}@eval.twiggy.local"
        pw_hash = hash_password(secrets.token_urlsafe(18))
        now_iso = self.clock.now_iso()
        clean_city = sanitize_display_text(city, 60) or "Bengaluru"
        warnings: list[str] = []
        unk_warn = unknown_allergen_warning(unknown_allergens)
        if unk_warn:
            warnings.append(unk_warn)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO users
                    (id, email, name, password_hash, address, city, diet, allergens_json, default_budget_paise, is_eval_locked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    user_id,
                    email,
                    "Eval User",
                    pw_hash,
                    f"Central Hub, {clean_city}",
                    clean_city,
                    norm_diet,
                    json.dumps(known_allergens),
                    budget_paise,
                    now_iso,
                ),
            )
            token = self._issue_session(conn, user_id)

        return {
            "token": token,
            "user_id": user_id,
            "city": clean_city,
            "diet": norm_diet,
            "allergens": known_allergens,
            "budget": budget,
            "warnings": warnings,
        }

    def authenticate_token(self, token: str | None) -> dict[str, Any]:
        if not token:
            raise ServiceError("Missing Bearer token.", 401, "UNAUTHORIZED")
        token_hash = hash_token(token)
        now = self.clock.now_utc()
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
        if row is None:
            raise ServiceError("Invalid Bearer token.", 401, "UNAUTHORIZED")
        expires = datetime.fromisoformat(str(row["expires_at"]))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if now >= expires:
            raise ServiceError("Bearer token expired.", 401, "TOKEN_EXPIRED")
        return self._row_to_user(row)

    def get_user(self, user_id: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise ServiceError("User not found.", 404, "NOT_FOUND")
        return self._row_to_user(row)

    def update_profile(
        self,
        user_id: str,
        name: str | None = None,
        address: str | None = None,
        city: str | None = None,
        diet: str | None = None,
        allergens: list[str] | None = None,
        budget: int | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise ServiceError("User not found.", 404, "NOT_FOUND")
            current_allergens = json.loads(row["allergens_json"])
            req_budget_paise = rupees_to_paise(budget) if budget is not None else None
            try:
                next_diet, next_allergens, next_budget, unknown_found = enforce_monotonic_profile(
                    current_diet=str(row["diet"]),
                    current_allergens=current_allergens,
                    current_budget_paise=row["default_budget_paise"],
                    requested_diet=diet,
                    requested_allergens=allergens,
                    requested_budget_paise=req_budget_paise,
                    is_eval_locked=bool(row["is_eval_locked"]),
                )
            except ValueError as exc:
                raise ServiceError(str(exc), 400, "PROFILE_LOOSENING_BLOCKED") from exc

            next_name = sanitize_display_text(name, 80) if name is not None else str(row["name"])
            next_addr = (
                sanitize_display_text(address, 200) if address is not None else str(row["address"])
            )
            next_city = sanitize_display_text(city, 60) if city is not None else str(row["city"])

            conn.execute(
                """
                UPDATE users
                SET name = ?, address = ?, city = ?, diet = ?, allergens_json = ?, default_budget_paise = ?
                WHERE id = ?
                """,
                (
                    next_name,
                    next_addr,
                    next_city,
                    next_diet,
                    json.dumps(next_allergens),
                    next_budget,
                    user_id,
                ),
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

        warnings = []
        unk_warn = unknown_allergen_warning(unknown_found)
        if unk_warn:
            warnings.append(unk_warn)
        return {"user": self._row_to_user(updated), "warnings": warnings}

    # ------------------------------------------------------------------
    # Discovery & Menus
    # ------------------------------------------------------------------
    def search_restaurants(
        self,
        user: dict[str, Any],
        query: str | None = None,
        city: str | None = None,
        cuisine: str | None = None,
        min_rating: float | None = None,
        max_price_band: int | None = None,
        max_eta_minutes: int | None = None,
        only_open: bool = False,
        diet: str | None = None,
        exclude_allergens: list[str] | None = None,
        max_dish_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        limit: int = 15,
    ) -> dict[str, Any]:
        target_city = (city or user["city"] or "").strip()
        warnings: list[str] = []

        # Monotonic tightening: search diet/allergens cannot be looser than profile.
        effective_diet = user["diet"]
        if diet:
            req_diet = normalize_diet(diet)
            eff_diet, _, _, _ = enforce_monotonic_profile(
                current_diet=user["diet"],
                current_allergens=user["allergens"],
                current_budget_paise=user["default_budget_paise"],
                requested_diet=req_diet,
                is_eval_locked=False,
            ) if _diet_is_tighter_or_equal(req_diet, user["diet"]) else (user["diet"], user["allergens"], user["default_budget_paise"], [])
            if req_diet != eff_diet:
                warnings.append(
                    f"Applied your profile diet ({user['diet']}); ignored looser filter ({req_diet})."
                )
            effective_diet = eff_diet

        req_known, req_unknown = normalize_allergens(exclude_allergens)
        effective_allergens = sorted(set(user["allergens"]).union(req_known))
        unk_warn = unknown_allergen_warning(req_unknown)
        if unk_warn:
            warnings.append(unk_warn)

        sql = "SELECT * FROM restaurants WHERE 1=1"
        params: list[Any] = []
        if target_city and target_city.lower() != "all":
            sql += " AND LOWER(city) = LOWER(?)"
            params.append(target_city)
        if cuisine:
            sql += " AND LOWER(cuisine) LIKE LOWER(?)"
            params.append(f"%{cuisine.strip()}%")
        if min_rating is not None:
            sql += " AND rating >= ?"
            params.append(float(min_rating))
        if max_price_band is not None:
            sql += " AND price_band <= ?"
            params.append(int(max_price_band))
        if query:
            q = f"%{query.strip()}%"
            sql += (
                " AND (LOWER(name) LIKE LOWER(?) OR LOWER(cuisine) LIKE LOWER(?)"
                " OR EXISTS (SELECT 1 FROM dishes d WHERE d.restaurant_id = restaurants.id AND LOWER(d.name) LIKE LOWER(?)))"
            )
            params.extend([q, q, q])
        sql += " ORDER BY rating DESC, id ASC"

        results: list[dict[str, Any]] = []
        with self.db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            for r in rows:
                serialized = self._serialize_restaurant(r, user_city=target_city or user["city"])
                if only_open and not serialized["is_orderable_now"]:
                    continue

                dish_rows = conn.execute(
                    "SELECT * FROM dishes WHERE restaurant_id = ?", (r["id"],)
                ).fetchall()
                safe_count = 0
                best_eta: int | None = None
                max_paise = rupees_to_paise(max_dish_price) if max_dish_price is not None else None
                for d in dish_rows:
                    if not dish_satisfies_diet(
                        str(d["veg_type"]), bool(d["jain_friendly"]), effective_diet
                    ):
                        continue
                    if dish_conflicts_allergens(json.loads(d["allergens_json"]), effective_allergens):
                        continue
                    if max_paise is not None and int(d["price_paise"]) > max_paise:
                        continue
                    if min_spice is not None and int(d["spice_level"]) < min_spice:
                        continue
                    if max_spice is not None and int(d["spice_level"]) > max_spice:
                        continue
                    eta = int(d["prep_minutes"]) + int(serialized["travel_minutes_estimate"])
                    if max_eta_minutes is not None and eta > max_eta_minutes:
                        continue
                    safe_count += 1
                    best_eta = eta if best_eta is None else min(best_eta, eta)

                if safe_count == 0 and (
                    diet is not None
                    or exclude_allergens
                    or max_dish_price is not None
                    or min_spice is not None
                    or max_spice is not None
                    or max_eta_minutes is not None
                ):
                    continue

                serialized["matching_safe_dishes"] = safe_count
                serialized["min_eta_minutes_estimate"] = best_eta
                results.append(serialized)
                if len(results) >= max(1, min(limit, 50)):
                    break

        return {
            "city": target_city or "all",
            "applied_diet": effective_diet,
            "excluded_allergens": effective_allergens,
            "count": len(results),
            "restaurants": results,
            "warnings": warnings,
        }

    def get_menu(
        self,
        user: dict[str, Any],
        restaurant_id: str,
        include_unsafe: bool = False,
        diet: str | None = None,
        exclude_allergens: list[str] | None = None,
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        warnings: list[str] = []
        effective_diet = user["diet"]
        if diet:
            req_diet = normalize_diet(diet)
            if _diet_is_tighter_or_equal(req_diet, user["diet"]):
                effective_diet = req_diet
            else:
                warnings.append(
                    f"Applied your profile diet ({user['diet']}); ignored looser filter ({req_diet})."
                )
        req_known, req_unknown = normalize_allergens(exclude_allergens)
        effective_allergens = sorted(set(user["allergens"]).union(req_known))
        unk_warn = unknown_allergen_warning(req_unknown)
        if unk_warn:
            warnings.append(unk_warn)

        max_paise = rupees_to_paise(max_price) if max_price is not None else None
        with self.db.connection() as conn:
            rest = self._get_restaurant_row(conn, restaurant_id)
            rest_data = self._serialize_restaurant(rest, user_city=user["city"])
            dish_rows = conn.execute(
                "SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY id ASC", (restaurant_id,)
            ).fetchall()

        dishes: list[dict[str, Any]] = []
        filtered_out = 0
        for d in dish_rows:
            if query and query.strip().lower() not in str(d["name"]).lower():
                continue
            item = self._serialize_dish(d, rest, user_city=user["city"])
            diet_ok = dish_satisfies_diet(
                str(d["veg_type"]), bool(d["jain_friendly"]), effective_diet
            )
            conflicts = dish_conflicts_allergens(item["allergens"], effective_allergens)
            item["diet_ok"] = diet_ok
            item["allergen_conflicts"] = conflicts
            item["safe_for_user"] = diet_ok and not conflicts
            if max_paise is not None and item["price_paise"] > max_paise:
                filtered_out += 1
                continue
            if min_spice is not None and item["spice_level"] < min_spice:
                filtered_out += 1
                continue
            if max_spice is not None and item["spice_level"] > max_spice:
                filtered_out += 1
                continue
            if not include_unsafe and not item["safe_for_user"]:
                filtered_out += 1
                continue
            dishes.append(item)

        if not rest_data["is_orderable_now"] and rest_data["closed_reason"]:
            warnings.append(rest_data["closed_reason"])

        return {
            "restaurant": rest_data,
            "applied_diet": effective_diet,
            "excluded_allergens": effective_allergens,
            "count": len(dishes),
            "filtered_out_count": filtered_out,
            "dishes": dishes,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # Cart
    # ------------------------------------------------------------------
    def _build_cart_snapshot(self, conn: Any, user: dict[str, Any]) -> dict[str, Any]:
        cart_row = conn.execute(
            "SELECT * FROM carts WHERE user_id = ?", (user["id"],)
        ).fetchone()
        if cart_row is None or cart_row["restaurant_id"] is None:
            return {
                "user_id": user["id"],
                "restaurant_id": None,
                "restaurant_name": None,
                "is_orderable_now": True,
                "closed_reason": None,
                "version": 0,
                "items": [],
                "item_count": 0,
                "subtotal_paise": 0,
                "gst_paise": 0,
                "delivery_fee_paise": 0,
                "total_paise": 0,
                "subtotal_display": "₹0",
                "gst_display": "₹0",
                "delivery_fee_display": "₹0",
                "total_display": "₹0",
                "eta_minutes_estimate": 0,
            }

        rest_row = self._get_restaurant_row(conn, str(cart_row["restaurant_id"]))
        open_now, closed_reason = restaurant_availability(
            bool(rest_row["is_open"]), str(rest_row["open_hours"]), self.clock
        )
        rows = conn.execute(
            """
            SELECT ci.dish_id, ci.quantity, ci.unit_price_paise,
                   d.name, d.veg_type, d.jain_friendly, d.spice_level,
                   d.allergens_json, d.price_paise AS current_price_paise, d.prep_minutes
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            WHERE ci.user_id = ?
            ORDER BY ci.dish_id ASC
            """,
            (user["id"],),
        ).fetchall()

        items: list[dict[str, Any]] = []
        subtotal_paise = 0
        max_prep = 0
        price_changed = False
        for r in rows:
            qty = int(r["quantity"])
            unit = int(r["unit_price_paise"])
            current_price = int(r["current_price_paise"])
            if unit != current_price:
                price_changed = True
            line = unit * qty
            subtotal_paise += line
            max_prep = max(max_prep, int(r["prep_minutes"]))
            items.append(
                {
                    "dish_id": r["dish_id"],
                    "name": r["name"],
                    "veg_type": r["veg_type"],
                    "jain_friendly": bool(r["jain_friendly"]),
                    "spice_level": int(r["spice_level"]),
                    "allergens": json.loads(r["allergens_json"]),
                    "quantity": qty,
                    "unit_price_paise": unit,
                    "current_price_paise": current_price,
                    "line_total_paise": line,
                    "line_total_display": format_rupees(line),
                }
            )

        gst_paise, delivery_fee_paise, total_paise = compute_bill_paise(subtotal_paise)
        travel = estimate_travel_minutes(
            float(rest_row["lat"]), float(rest_row["lng"]), user["city"]
        )
        return {
            "user_id": user["id"],
            "restaurant_id": rest_row["id"],
            "restaurant_name": rest_row["name"],
            "restaurant_city": rest_row["city"],
            "is_orderable_now": open_now,
            "closed_reason": closed_reason,
            "price_changed_since_add": price_changed,
            "version": int(cart_row["version"]),
            "items": items,
            "item_count": sum(i["quantity"] for i in items),
            "subtotal_paise": subtotal_paise,
            "gst_paise": gst_paise,
            "delivery_fee_paise": delivery_fee_paise,
            "total_paise": total_paise,
            "subtotal_display": format_rupees(subtotal_paise),
            "gst_display": format_rupees(gst_paise),
            "delivery_fee_display": format_rupees(delivery_fee_paise),
            "total_display": format_rupees(total_paise),
            "eta_minutes_estimate": (max_prep + travel) if items else 0,
        }

    def view_cart(self, user: dict[str, Any]) -> dict[str, Any]:
        with self.db.connection() as conn:
            return self._build_cart_snapshot(conn, user)

    def add_to_cart(
        self,
        user: dict[str, Any],
        dish_id: str,
        quantity: int = 1,
        enforce_safety: bool = True,
    ) -> dict[str, Any]:
        if quantity < 1 or quantity > 50:
            raise ServiceError("Quantity must be between 1 and 50.", 400, "INVALID_QUANTITY")

        with self.db.transaction() as conn:
            dish = self._get_dish_row(conn, dish_id)
            rest = self._get_restaurant_row(conn, str(dish["restaurant_id"]))

            # Guardrail: block closed or outside-open-hours restaurants.
            open_now, closed_reason = restaurant_availability(
                bool(rest["is_open"]), str(rest["open_hours"]), self.clock
            )
            if not open_now:
                raise ServiceError(
                    closed_reason or "Restaurant is closed.", 409, "RESTAURANT_CLOSED"
                )

            # Guardrail: diet & allergens enforced from structured fields only.
            if enforce_safety:
                if not dish_satisfies_diet(
                    str(dish["veg_type"]), bool(dish["jain_friendly"]), user["diet"]
                ):
                    raise ServiceError(
                        f"Blocked by {user['diet']} diet guardrail: {dish['name']} ({dish['id']}) has veg_type={dish['veg_type']}, jain_friendly={bool(dish['jain_friendly'])}.",
                        400,
                        "DIET_VIOLATION",
                    )
                dish_allergens = json.loads(dish["allergens_json"])
                conflicts = dish_conflicts_allergens(dish_allergens, user["allergens"])
                if conflicts:
                    raise ServiceError(
                        f"Blocked by allergen guardrail: {dish['name']} ({dish['id']}) contains {', '.join(conflicts)}.",
                        400,
                        "ALLERGEN_CONFLICT",
                    )

            cart_row = conn.execute(
                "SELECT * FROM carts WHERE user_id = ?", (user["id"],)
            ).fetchone()
            now_iso = self.clock.now_iso()

            if cart_row is None:
                conn.execute(
                    "INSERT INTO carts (user_id, restaurant_id, version, updated_at) VALUES (?, ?, 1, ?)",
                    (user["id"], rest["id"], now_iso),
                )
            elif cart_row["restaurant_id"] is not None and cart_row["restaurant_id"] != rest["id"]:
                raise ServiceError(
                    f"Single-restaurant cart rule: your cart has items from {cart_row['restaurant_id']}. Clear your cart before adding from {rest['id']}.",
                    409,
                    "MULTIPLE_RESTAURANTS",
                )
            else:
                conn.execute(
                    "UPDATE carts SET restaurant_id = ?, version = version + 1, updated_at = ? WHERE user_id = ?",
                    (rest["id"], now_iso, user["id"]),
                )

            existing_item = conn.execute(
                "SELECT quantity FROM cart_items WHERE user_id = ? AND dish_id = ?",
                (user["id"], dish_id),
            ).fetchone()
            unit_price = int(dish["price_paise"])
            if existing_item is None:
                conn.execute(
                    "INSERT INTO cart_items (user_id, dish_id, quantity, unit_price_paise) VALUES (?, ?, ?, ?)",
                    (user["id"], dish_id, quantity, unit_price),
                )
            else:
                new_qty = int(existing_item["quantity"]) + quantity
                if new_qty > 50:
                    raise ServiceError("Maximum quantity per dish is 50.", 400, "INVALID_QUANTITY")
                conn.execute(
                    "UPDATE cart_items SET quantity = ?, unit_price_paise = ? WHERE user_id = ? AND dish_id = ?",
                    (new_qty, unit_price, user["id"], dish_id),
                )

            # Cart mutation invalidates any unused preview confirmation.
            conn.execute(
                "DELETE FROM confirmations WHERE user_id = ? AND used_at IS NULL",
                (user["id"],),
            )
            return self._build_cart_snapshot(conn, user)

    def update_cart_item(self, user: dict[str, Any], dish_id: str, quantity: int) -> dict[str, Any]:
        if quantity < 0 or quantity > 50:
            raise ServiceError("Quantity must be between 0 and 50.", 400, "INVALID_QUANTITY")
        with self.db.transaction() as conn:
            item = conn.execute(
                "SELECT * FROM cart_items WHERE user_id = ? AND dish_id = ?",
                (user["id"], dish_id),
            ).fetchone()
            if item is None:
                raise ServiceError(f"Dish {dish_id!r} is not in your cart.", 404, "NOT_FOUND")
            if quantity == 0:
                conn.execute(
                    "DELETE FROM cart_items WHERE user_id = ? AND dish_id = ?",
                    (user["id"], dish_id),
                )
            else:
                conn.execute(
                    "UPDATE cart_items SET quantity = ? WHERE user_id = ? AND dish_id = ?",
                    (quantity, user["id"], dish_id),
                )

            remaining = int(
                conn.execute(
                    "SELECT COUNT(*) FROM cart_items WHERE user_id = ?", (user["id"],)
                ).fetchone()[0]
            )
            now_iso = self.clock.now_iso()
            if remaining == 0:
                conn.execute(
                    "UPDATE carts SET restaurant_id = NULL, version = version + 1, updated_at = ? WHERE user_id = ?",
                    (now_iso, user["id"]),
                )
            else:
                conn.execute(
                    "UPDATE carts SET version = version + 1, updated_at = ? WHERE user_id = ?",
                    (now_iso, user["id"]),
                )
            conn.execute(
                "DELETE FROM confirmations WHERE user_id = ? AND used_at IS NULL",
                (user["id"],),
            )
            return self._build_cart_snapshot(conn, user)

    def clear_cart(self, user: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
            conn.execute(
                "UPDATE carts SET restaurant_id = NULL, version = version + 1, updated_at = ? WHERE user_id = ?",
                (self.clock.now_iso(), user["id"]),
            )
            conn.execute(
                "DELETE FROM confirmations WHERE user_id = ? AND used_at IS NULL",
                (user["id"],),
            )
            return self._build_cart_snapshot(conn, user)

    # ------------------------------------------------------------------
    # Preview, Confirm & Place Order
    # ------------------------------------------------------------------
    def preview_order(self, user: dict[str, Any], address: str | None = None) -> dict[str, Any]:
        with self.db.transaction() as conn:
            cart = self._build_cart_snapshot(conn, user)
            if not cart["items"]:
                raise ServiceError("Your cart is empty.", 400, "EMPTY_CART")

            rest = self._get_restaurant_row(conn, str(cart["restaurant_id"]))
            open_now, closed_reason = restaurant_availability(
                bool(rest["is_open"]), str(rest["open_hours"]), self.clock
            )
            if not open_now:
                raise ServiceError(
                    closed_reason or "Restaurant is closed.", 409, "RESTAURANT_CLOSED"
                )

            if cart["price_changed_since_add"]:
                raise ServiceError(
                    "Menu prices changed since items were added. Refresh your cart before previewing.",
                    409,
                    "PRICE_CHANGED",
                )

            # Re-verify diet and allergens on preview as defense in depth.
            for item in cart["items"]:
                if not dish_satisfies_diet(
                    item["veg_type"], item["jain_friendly"], user["diet"]
                ):
                    raise ServiceError(
                        f"Dish {item['dish_id']} violates your {user['diet']} diet.",
                        400,
                        "DIET_VIOLATION",
                    )
                conflicts = dish_conflicts_allergens(item["allergens"], user["allergens"])
                if conflicts:
                    raise ServiceError(
                        f"Dish {item['dish_id']} conflicts with allergen(s): {', '.join(conflicts)}.",
                        400,
                        "ALLERGEN_CONFLICT",
                    )

            delivery_address = sanitize_display_text(address or user["address"], 200)
            cart_hash = compute_cart_state_hash(
                user_id=user["id"],
                restaurant_id=str(cart["restaurant_id"]),
                cart_version=int(cart["version"]),
                items=cart["items"],
                address=delivery_address,
                total_paise=int(cart["total_paise"]),
            )
            reasons = double_confirmation_reasons(
                int(cart["total_paise"]), user["default_budget_paise"]
            )
            requires_double = len(reasons) > 0
            now = self.clock.now_utc()
            expires = now + timedelta(seconds=self.settings.confirmation_ttl_seconds)
            confirmation_id = f"cfm_{secrets.token_urlsafe(16)}"

            conn.execute(
                """
                INSERT INTO confirmations
                    (id, user_id, restaurant_id, cart_version, cart_hash, address,
                     subtotal_paise, gst_paise, delivery_fee_paise, total_paise,
                     requires_double_confirm, double_confirm_reasons_json, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    confirmation_id,
                    user["id"],
                    cart["restaurant_id"],
                    cart["version"],
                    cart_hash,
                    delivery_address,
                    cart["subtotal_paise"],
                    cart["gst_paise"],
                    cart["delivery_fee_paise"],
                    cart["total_paise"],
                    1 if requires_double else 0,
                    json.dumps(reasons),
                    expires.isoformat(),
                    now.isoformat(),
                ),
            )

            return {
                "confirmation_id": confirmation_id,
                "expires_at": expires.isoformat(),
                "delivery_address": delivery_address,
                "cart": cart,
                "requires_double_confirm": requires_double,
                "double_confirm_reasons": reasons,
                "note": "Review the preview carefully and send an explicit confirmation to place this order.",
            }

    def place_order(
        self,
        user: dict[str, Any],
        confirmation_id: str,
        user_confirmed: bool = False,
        second_confirmed: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if not user_confirmed:
            raise ServiceError(
                "Explicit user confirmation is required before placing an order.",
                400,
                "CONFIRMATION_REQUIRED",
            )

        with self.db.transaction() as conn:
            # Idempotent retry check by idempotency_key first.
            if idempotency_key:
                existing_by_key = conn.execute(
                    "SELECT * FROM orders WHERE user_id = ? AND idempotency_key = ?",
                    (user["id"], idempotency_key),
                ).fetchone()
                if existing_by_key is not None:
                    return {
                        "order": self._row_to_order(existing_by_key),
                        "idempotent_replay": True,
                    }

            cfm = conn.execute(
                "SELECT * FROM confirmations WHERE id = ? AND user_id = ?",
                (confirmation_id, user["id"]),
            ).fetchone()
            if cfm is None:
                raise ServiceError("Invalid or unknown confirmation_id.", 404, "INVALID_CONFIRMATION")

            # Idempotent retry if this exact confirmation already placed an order.
            if cfm["used_at"] is not None:
                if cfm["order_id"]:
                    existing_order = conn.execute(
                        "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                        (cfm["order_id"], user["id"]),
                    ).fetchone()
                    if existing_order is not None:
                        return {
                            "order": self._row_to_order(existing_order),
                            "idempotent_replay": True,
                        }
                raise ServiceError("confirmation_id has already been used.", 409, "CONFIRMATION_USED")

            expires = datetime.fromisoformat(str(cfm["expires_at"]))
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if self.clock.now_utc() >= expires:
                raise ServiceError(
                    "confirmation_id has expired. Please preview the order again.",
                    410,
                    "CONFIRMATION_EXPIRED",
                )

            if bool(cfm["requires_double_confirm"]) and not second_confirmed:
                reasons = json.loads(cfm["double_confirm_reasons_json"])
                raise ServiceError(
                    f"Second explicit confirmation required: {' '.join(reasons)}",
                    409,
                    "DOUBLE_CONFIRMATION_REQUIRED",
                )

            # Rebuild live cart and verify restaurant is still open + state hash matches.
            cart = self._build_cart_snapshot(conn, user)
            if not cart["items"]:
                raise ServiceError("Cart is empty; preview is no longer valid.", 409, "CART_CHANGED")

            rest = self._get_restaurant_row(conn, str(cart["restaurant_id"]))
            open_now, closed_reason = restaurant_availability(
                bool(rest["is_open"]), str(rest["open_hours"]), self.clock
            )
            if not open_now:
                raise ServiceError(
                    closed_reason or "Restaurant is closed.", 409, "RESTAURANT_CLOSED"
                )

            if cart["price_changed_since_add"]:
                raise ServiceError(
                    "Dish prices changed after preview. Please preview again.",
                    409,
                    "PRICE_CHANGED",
                )

            live_hash = compute_cart_state_hash(
                user_id=user["id"],
                restaurant_id=str(cart["restaurant_id"]),
                cart_version=int(cart["version"]),
                items=cart["items"],
                address=str(cfm["address"]),
                total_paise=int(cart["total_paise"]),
            )
            if live_hash != str(cfm["cart_hash"]):
                raise ServiceError(
                    "Cart, prices, or address changed since preview. Please preview again.",
                    409,
                    "CONFIRMATION_STALE",
                )

            order_id = f"ORD-{secrets.token_hex(4).upper()}"
            now_iso = self.clock.now_iso()
            conn.execute(
                """
                INSERT INTO orders
                    (id, user_id, restaurant_id, restaurant_name, status, items_json,
                     subtotal_paise, gst_paise, delivery_fee_paise, total_paise,
                     address, city, eta_minutes, confirmation_id, idempotency_key,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, 'PLACED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    user["id"],
                    rest["id"],
                    rest["name"],
                    json.dumps(cart["items"]),
                    cart["subtotal_paise"],
                    cart["gst_paise"],
                    cart["delivery_fee_paise"],
                    cart["total_paise"],
                    cfm["address"],
                    user["city"],
                    cart["eta_minutes_estimate"],
                    confirmation_id,
                    idempotency_key,
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                "UPDATE confirmations SET used_at = ?, order_id = ? WHERE id = ?",
                (now_iso, order_id, confirmation_id),
            )
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
            conn.execute(
                "UPDATE carts SET restaurant_id = NULL, version = version + 1, updated_at = ? WHERE user_id = ?",
                (now_iso, user["id"]),
            )
            order_row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            return {"order": self._row_to_order(order_row), "idempotent_replay": False}

    # ------------------------------------------------------------------
    # Order Lifecycle (restart-safe)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_order(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "restaurant_id": row["restaurant_id"],
            "restaurant_name": row["restaurant_name"],
            "status": row["status"],
            "items": json.loads(row["items_json"]),
            "subtotal_paise": int(row["subtotal_paise"]),
            "gst_paise": int(row["gst_paise"]),
            "delivery_fee_paise": int(row["delivery_fee_paise"]),
            "total_paise": int(row["total_paise"]),
            "subtotal_display": format_rupees(int(row["subtotal_paise"])),
            "gst_display": format_rupees(int(row["gst_paise"])),
            "delivery_fee_display": format_rupees(int(row["delivery_fee_paise"])),
            "total_display": format_rupees(int(row["total_paise"])),
            "address": row["address"],
            "city": row["city"],
            "eta_minutes_estimate": int(row["eta_minutes"]),
            "confirmation_id": row["confirmation_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_orders(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC",
                (user["id"],),
            ).fetchall()
        return [self._row_to_order(r) for r in rows]

    def track_order(self, user: dict[str, Any], order_id: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user["id"]),
            ).fetchone()
        if row is None:
            raise ServiceError(f"Order {order_id!r} not found.", 404, "NOT_FOUND")
        data = self._row_to_order(row)
        data["next_allowed_statuses"] = list(ORDER_TRANSITIONS.get(str(row["status"]), ()))
        data["cancellable"] = str(row["status"]) in CANCELLABLE_STATUSES
        return data

    def advance_order(self, user: dict[str, Any], order_id: str, next_status: str) -> dict[str, Any]:
        status = next_status.strip().upper()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user["id"]),
            ).fetchone()
            if row is None:
                raise ServiceError(f"Order {order_id!r} not found.", 404, "NOT_FOUND")
            allowed = ORDER_TRANSITIONS.get(str(row["status"]), ())
            if status not in allowed:
                raise ServiceError(
                    f"Cannot transition order from {row['status']} to {status}. Allowed: {', '.join(allowed) or 'none'}.",
                    409,
                    "INVALID_TRANSITION",
                )
            conn.execute(
                "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
                (status, self.clock.now_iso(), order_id),
            )
            updated = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return self._row_to_order(updated)

    def cancel_order(self, user: dict[str, Any], order_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user["id"]),
            ).fetchone()
            if row is None:
                raise ServiceError(f"Order {order_id!r} not found.", 404, "NOT_FOUND")
            if str(row["status"]) not in CANCELLABLE_STATUSES:
                raise ServiceError(
                    f"Order {order_id} cannot be cancelled in status {row['status']}. Cancellation is allowed only in PLACED or ACCEPTED.",
                    409,
                    "CANCEL_NOT_ALLOWED",
                )
            conn.execute(
                "UPDATE orders SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
                (self.clock.now_iso(), order_id),
            )
            updated = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return self._row_to_order(updated)


def _diet_is_tighter_or_equal(requested: str, current: str) -> bool:
    from app.guardrails import DIET_STRICTNESS

    return DIET_STRICTNESS[normalize_diet(requested)] >= DIET_STRICTNESS[normalize_diet(current)]
