"""Bonus Feature: Genie Distance Sync — multi-city video-call party ordering & ETA alignment."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from app.clock import restaurant_availability
from app.guardrails import (
    compute_bill_paise,
    dish_conflicts_allergens,
    dish_satisfies_diet,
    double_confirmation_reasons,
    estimate_travel_minutes,
    format_rupees,
    normalize_allergens,
    normalize_diet,
    rupees_to_paise,
    sanitize_display_text,
    unknown_allergen_warning,
)
from app.service import ServiceError, TwiggyService


class DistanceSyncService:
    """Manages shared multi-address/multi-city party sessions, ETA sync, and split ledgers."""

    def __init__(self, core: TwiggyService) -> None:
        self.core = core
        self.db = core.db
        self.clock = core.clock

    def _build_upi_uri(self, note: str, amount_paise: int) -> str:
        """Build an informational UPI deep link (never claimed as payment-verified)."""
        amount_str = f"{amount_paise / 100:.2f}"
        safe_note = quote(note[:40])
        return f"upi://pay?pa=twiggy-sync@example&pn=Twiggy%20Distance%20Sync&am={amount_str}&cu=INR&tn={safe_note}"

    def _get_session_row(self, conn: Any, invite_code: str) -> Any:
        row = conn.execute(
            "SELECT * FROM sync_sessions WHERE invite_code = ?", (invite_code.strip(),)
        ).fetchone()
        if row is None:
            raise ServiceError("Distance Sync link not found.", 404, "SYNC_NOT_FOUND")
        expires = datetime.fromisoformat(str(row["expires_at"]))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if self.clock.now_utc() >= expires and str(row["status"]) not in {"PLACED", "CANCELLED"}:
            raise ServiceError("Distance Sync link has expired.", 410, "SYNC_EXPIRED")
        return row

    def _recompute_eta_alignment(self, conn: Any, session_id: str) -> int:
        rows = conn.execute(
            "SELECT id, eta_minutes, items_json FROM sync_participants WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        active_etas = [
            int(r["eta_minutes"])
            for r in rows
            if json.loads(r["items_json"]) and int(r["eta_minutes"]) > 0
        ]
        target_eta = max(active_etas) if active_etas else 0
        for r in rows:
            has_items = bool(json.loads(r["items_json"]))
            delay = max(0, target_eta - int(r["eta_minutes"])) if has_items and target_eta > 0 else 0
            conn.execute(
                "UPDATE sync_participants SET recommended_delay_minutes = ? WHERE id = ?",
                (delay, r["id"]),
            )
        return target_eta

    def _clear_approvals_and_bump(self, conn: Any, session_id: str) -> int:
        now_iso = self.clock.now_iso()
        conn.execute(
            """
            UPDATE sync_sessions
            SET version = version + 1, status = CASE WHEN status = 'PREVIEWED' THEN 'OPEN' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (now_iso, session_id),
        )
        conn.execute(
            "UPDATE sync_participants SET approved = 0, approved_version = NULL WHERE session_id = ?",
            (session_id,),
        )
        row = conn.execute("SELECT version FROM sync_sessions WHERE id = ?", (session_id,)).fetchone()
        return int(row["version"])

    def _serialize_session(self, conn: Any, session_row: Any) -> dict[str, Any]:
        target_eta = self._recompute_eta_alignment(conn, str(session_row["id"]))
        p_rows = conn.execute(
            "SELECT * FROM sync_participants WHERE session_id = ? ORDER BY joined_at ASC",
            (session_row["id"],),
        ).fetchall()

        participants: list[dict[str, Any]] = []
        grand_subtotal = 0
        grand_gst = 0
        grand_fee = 0
        grand_total = 0
        zero_item_members: list[str] = []
        all_approved = len(p_rows) > 0
        ledger: list[dict[str, Any]] = []

        for r in p_rows:
            items = json.loads(r["items_json"])
            sub = int(r["subtotal_paise"])
            gst = int(r["gst_paise"])
            fee = int(r["delivery_fee_paise"])
            tot = int(r["total_paise"])
            grand_subtotal += sub
            grand_gst += gst
            grand_fee += fee
            grand_total += tot

            if not items:
                zero_item_members.append(str(r["display_name"]))
            approved = bool(r["approved"]) and r["approved_version"] == session_row["version"]
            if not approved:
                all_approved = False

            upi_uri = (
                self._build_upi_uri(f"Sync {session_row['title']} {r['city']}", tot)
                if tot > 0
                else None
            )
            participants.append(
                {
                    "id": r["id"],
                    "user_id": r["user_id"],
                    "is_host": r["user_id"] == session_row["host_user_id"],
                    "display_name": r["display_name"],
                    "city": r["city"],
                    "address": r["address"],
                    "diet": r["diet"],
                    "allergens": json.loads(r["allergens_json"]),
                    "budget": (int(r["budget_paise"]) // 100) if r["budget_paise"] is not None else None,
                    "restaurant_id": r["restaurant_id"],
                    "items": items,
                    "subtotal_paise": sub,
                    "gst_paise": gst,
                    "delivery_fee_paise": fee,
                    "total_paise": tot,
                    "total_display": format_rupees(tot),
                    "prep_minutes": int(r["prep_minutes"]),
                    "travel_minutes_estimate": int(r["travel_minutes"]),
                    "eta_minutes_estimate": int(r["eta_minutes"]),
                    "recommended_delay_minutes": int(r["recommended_delay_minutes"]),
                    "eta_note": (
                        f"Order now to hit ~{target_eta} min window"
                        if int(r["recommended_delay_minutes"]) == 0 and items
                        else (
                            f"Wait ~{int(r['recommended_delay_minutes'])} min so food arrives near ~{target_eta} min (estimate)"
                            if items
                            else "No items selected yet"
                        )
                    ),
                    "approved": approved,
                    "payment_status": r["payment_status"],
                    "payment_label": (
                        "self-marked paid"
                        if r["payment_status"] == "self_marked_paid"
                        else ("requested" if r["payment_status"] == "requested" else "unpaid")
                    ),
                    "upi_link": upi_uri,
                    "order_id": r["order_id"],
                }
            )
            if tot > 0:
                ledger.append(
                    {
                        "participant_id": r["id"],
                        "display_name": r["display_name"],
                        "city": r["city"],
                        "subtotal_paise": sub,
                        "gst_5pct_paise": gst,
                        "delivery_fee_paise": fee,
                        "total_paise": tot,
                        "total_display": format_rupees(tot),
                        "payment_status": r["payment_status"],
                        "upi_link": upi_uri,
                    }
                )

        double_reasons = double_confirmation_reasons(grand_total, None)
        return {
            "id": session_row["id"],
            "invite_code": session_row["invite_code"],
            "title": session_row["title"],
            "host_user_id": session_row["host_user_id"],
            "status": session_row["status"],
            "version": int(session_row["version"]),
            "expires_at": session_row["expires_at"],
            "eta_target_minutes_estimate": target_eta,
            "eta_disclaimer": "All ETAs are estimates (prep_minutes + estimated travel time), not live GPS guarantees.",
            "participants": participants,
            "zero_item_members": zero_item_members,
            "all_approved": all_approved,
            "grand_subtotal_paise": grand_subtotal,
            "grand_gst_paise": grand_gst,
            "grand_delivery_fee_paise": grand_fee,
            "grand_total_paise": grand_total,
            "grand_total_display": format_rupees(grand_total),
            "requires_double_confirm": len(double_reasons) > 0,
            "double_confirm_reasons": double_reasons,
            "ledger": ledger,
        }

    def create_session(
        self,
        host_user: dict[str, Any],
        title: str,
        display_name: str,
        city: str | None = None,
        address: str | None = None,
        ttl_minutes: int = 180,
    ) -> dict[str, Any]:
        session_id = f"sync_{secrets.token_hex(6)}"
        invite_code = secrets.token_urlsafe(12)
        now = self.clock.now_utc()
        expires = now + timedelta(minutes=ttl_minutes)
        safe_title = sanitize_display_text(title, 80) or "Video Call Dinner"
        safe_name = sanitize_display_text(display_name, 40) or "Host"
        safe_city = sanitize_display_text(city or host_user["city"], 60)
        safe_addr = sanitize_display_text(address or host_user["address"], 200)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_sessions
                    (id, invite_code, title, host_user_id, status, version, expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'OPEN', 1, ?, ?, ?)
                """,
                (session_id, invite_code, safe_title, host_user["id"], expires.isoformat(), now.isoformat(), now.isoformat()),
            )
            conn.execute(
                """
                INSERT INTO sync_participants
                    (id, session_id, user_id, display_name, city, address, diet, allergens_json, budget_paise, joined_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"pt_{secrets.token_hex(6)}",
                    session_id,
                    host_user["id"],
                    safe_name,
                    safe_city,
                    safe_addr,
                    host_user["diet"],
                    json.dumps(host_user["allergens"]),
                    host_user["default_budget_paise"],
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
            row = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (session_id,)).fetchone()
            return self._serialize_session(conn, row)

    def get_session(self, invite_code: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = self._get_session_row(conn, invite_code)
            return self._serialize_session(conn, row)

    def join_session(
        self,
        user: dict[str, Any],
        invite_code: str,
        display_name: str,
        city: str,
        address: str,
        diet: str | None = None,
        allergens: list[str] | None = None,
        budget: int | None = None,
    ) -> dict[str, Any]:
        safe_name = sanitize_display_text(display_name, 40) or "Guest"
        safe_city = sanitize_display_text(city, 60)
        safe_addr = sanitize_display_text(address, 200)
        known_req, unknown_req = normalize_allergens(allergens)
        merged_allergens = sorted(set(user["allergens"]).union(known_req))
        # Monotonic tightening against user's profile diet.
        from app.guardrails import DIET_STRICTNESS

        chosen_diet = user["diet"]
        if diet:
            req_diet = normalize_diet(diet)
            if DIET_STRICTNESS[req_diet] > DIET_STRICTNESS[chosen_diet]:
                chosen_diet = req_diet

        budget_paise = user["default_budget_paise"]
        if budget is not None:
            req_b = rupees_to_paise(budget)
            budget_paise = req_b if budget_paise is None else min(budget_paise, req_b)

        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            if str(s_row["status"]) in {"PLACED", "CANCELLED"}:
                raise ServiceError("Session is already closed.", 409, "SYNC_CLOSED")
            existing = conn.execute(
                "SELECT id FROM sync_participants WHERE session_id = ? AND user_id = ?",
                (s_row["id"], user["id"]),
            ).fetchone()
            now_iso = self.clock.now_iso()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO sync_participants
                        (id, session_id, user_id, display_name, city, address, diet, allergens_json, budget_paise, joined_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"pt_{secrets.token_hex(6)}",
                        s_row["id"],
                        user["id"],
                        safe_name,
                        safe_city,
                        safe_addr,
                        chosen_diet,
                        json.dumps(merged_allergens),
                        budget_paise,
                        now_iso,
                        now_iso,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE sync_participants
                    SET display_name = ?, city = ?, address = ?, diet = ?, allergens_json = ?, budget_paise = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_name, safe_city, safe_addr, chosen_diet, json.dumps(merged_allergens), budget_paise, now_iso, existing["id"]),
                )
            self._clear_approvals_and_bump(conn, str(s_row["id"]))
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            result = self._serialize_session(conn, refreshed)

        unk = unknown_allergen_warning(unknown_req)
        if unk:
            result["warnings"] = [unk]
        return result

    def add_dish_for_participant(
        self, user: dict[str, Any], invite_code: str, dish_id: str, quantity: int = 1
    ) -> dict[str, Any]:
        if quantity < 1 or quantity > 20:
            raise ServiceError("Quantity must be between 1 and 20.", 400, "INVALID_QUANTITY")
        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            if str(s_row["status"]) in {"PLACED", "CANCELLED"}:
                raise ServiceError("Cannot edit a placed or cancelled session.", 409, "SYNC_CLOSED")
            p_row = conn.execute(
                "SELECT * FROM sync_participants WHERE session_id = ? AND user_id = ?",
                (s_row["id"], user["id"]),
            ).fetchone()
            if p_row is None:
                raise ServiceError("Join the Distance Sync session first.", 403, "NOT_A_MEMBER")

            dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
            if dish is None:
                raise ServiceError(f"Dish {dish_id!r} not found.", 404, "NOT_FOUND")
            rest = conn.execute(
                "SELECT * FROM restaurants WHERE id = ?", (dish["restaurant_id"],)
            ).fetchone()
            if rest is None:
                raise ServiceError("Restaurant not found.", 404, "NOT_FOUND")

            open_now, reason = restaurant_availability(
                bool(rest["is_open"]), str(rest["open_hours"]), self.clock
            )
            if not open_now:
                raise ServiceError(reason or "Restaurant is closed.", 409, "RESTAURANT_CLOSED")

            if str(rest["city"]).lower() != str(p_row["city"]).lower():
                raise ServiceError(
                    f"Restaurant {rest['id']} is in {rest['city']}, not your delivery city ({p_row['city']}).",
                    400,
                    "CITY_MISMATCH",
                )

            p_diet = str(p_row["diet"])
            p_allergens = json.loads(p_row["allergens_json"])
            if not dish_satisfies_diet(str(dish["veg_type"]), bool(dish["jain_friendly"]), p_diet):
                raise ServiceError(
                    f"Blocked by {p_diet} guardrail for {p_row['display_name']}: {dish['name']} is {dish['veg_type']}.",
                    400,
                    "DIET_VIOLATION",
                )
            conflicts = dish_conflicts_allergens(json.loads(dish["allergens_json"]), p_allergens)
            if conflicts:
                raise ServiceError(
                    f"Blocked by allergen guardrail for {p_row['display_name']}: contains {', '.join(conflicts)}.",
                    400,
                    "ALLERGEN_CONFLICT",
                )

            if p_row["restaurant_id"] is not None and p_row["restaurant_id"] != rest["id"]:
                raise ServiceError(
                    f"One restaurant per participant leg. Clear your leg or keep ordering from {p_row['restaurant_id']}.",
                    409,
                    "MULTIPLE_RESTAURANTS",
                )

            items: list[dict[str, Any]] = json.loads(p_row["items_json"])
            unit = int(dish["price_paise"])
            found = False
            for item in items:
                if item["dish_id"] == dish_id:
                    item["quantity"] = int(item["quantity"]) + quantity
                    item["unit_price_paise"] = unit
                    item["line_total_paise"] = item["quantity"] * unit
                    found = True
                    break
            if not found:
                items.append(
                    {
                        "dish_id": dish["id"],
                        "name": dish["name"],
                        "quantity": quantity,
                        "unit_price_paise": unit,
                        "line_total_paise": unit * quantity,
                        "prep_minutes": int(dish["prep_minutes"]),
                    }
                )

            subtotal = sum(int(i["line_total_paise"]) for i in items)
            gst, fee, total = compute_bill_paise(subtotal)
            prep = max(int(i["prep_minutes"]) for i in items)
            travel = estimate_travel_minutes(float(rest["lat"]), float(rest["lng"]), str(p_row["city"]))
            eta = prep + travel

            conn.execute(
                """
                UPDATE sync_participants
                SET restaurant_id = ?, items_json = ?, subtotal_paise = ?, gst_paise = ?,
                    delivery_fee_paise = ?, total_paise = ?, prep_minutes = ?,
                    travel_minutes = ?, eta_minutes = ?, updated_at = ?
                WHERE id = ?
                """,
                (rest["id"], json.dumps(items), subtotal, gst, fee, total, prep, travel, eta, self.clock.now_iso(), p_row["id"]),
            )
            self._clear_approvals_and_bump(conn, str(s_row["id"]))
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)

    def leave_session(self, user: dict[str, Any], invite_code: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            if str(s_row["host_user_id"]) == user["id"]:
                raise ServiceError("Host cannot leave without cancelling the session.", 400, "HOST_CANNOT_LEAVE")
            conn.execute(
                "DELETE FROM sync_participants WHERE session_id = ? AND user_id = ?",
                (s_row["id"], user["id"]),
            )
            self._clear_approvals_and_bump(conn, str(s_row["id"]))
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)

    def approve_participant(self, user: dict[str, Any], invite_code: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            p_row = conn.execute(
                "SELECT * FROM sync_participants WHERE session_id = ? AND user_id = ?",
                (s_row["id"], user["id"]),
            ).fetchone()
            if p_row is None:
                raise ServiceError("You are not a participant in this session.", 403, "NOT_A_MEMBER")
            conn.execute(
                "UPDATE sync_participants SET approved = 1, approved_version = ?, updated_at = ? WHERE id = ?",
                (s_row["version"], self.clock.now_iso(), p_row["id"]),
            )
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)

    def mark_payment(self, user: dict[str, Any], invite_code: str, status: str) -> dict[str, Any]:
        if status not in {"requested", "self_marked_paid"}:
            raise ServiceError(
                "Payment status may only be 'requested' or 'self_marked_paid' (never 'verified').",
                400,
                "INVALID_PAYMENT_STATUS",
            )
        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            p_row = conn.execute(
                "SELECT * FROM sync_participants WHERE session_id = ? AND user_id = ?",
                (s_row["id"], user["id"]),
            ).fetchone()
            if p_row is None:
                raise ServiceError("You are not a participant in this session.", 403, "NOT_A_MEMBER")
            conn.execute(
                "UPDATE sync_participants SET payment_status = ?, updated_at = ? WHERE id = ?",
                (status, self.clock.now_iso(), p_row["id"]),
            )
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)

    def suggest_aligned_restaurants(self, invite_code: str, target_eta: int | None = None) -> dict[str, Any]:
        """Suggest open, guardrail-safe restaurants per city whose ETA aligns closest to target_eta."""
        with self.db.connection() as conn:
            s_row = self._get_session_row(conn, invite_code)
            target = target_eta or self._recompute_eta_alignment(conn, str(s_row["id"])) or 35
            p_rows = conn.execute(
                "SELECT * FROM sync_participants WHERE session_id = ? ORDER BY joined_at ASC",
                (s_row["id"],),
            ).fetchall()

            suggestions: list[dict[str, Any]] = []
            for p in p_rows:
                p_diet = str(p["diet"])
                p_allergens = json.loads(p["allergens_json"])
                rests = conn.execute(
                    "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?)", (p["city"],)
                ).fetchall()
                candidates: list[dict[str, Any]] = []
                for r in rests:
                    open_now, _ = restaurant_availability(
                        bool(r["is_open"]), str(r["open_hours"]), self.clock
                    )
                    if not open_now:
                        continue
                    dishes = conn.execute(
                        "SELECT * FROM dishes WHERE restaurant_id = ?", (r["id"],)
                    ).fetchall()
                    safe_dishes = [
                        d
                        for d in dishes
                        if dish_satisfies_diet(str(d["veg_type"]), bool(d["jain_friendly"]), p_diet)
                        and not dish_conflicts_allergens(json.loads(d["allergens_json"]), p_allergens)
                    ]
                    if not safe_dishes:
                        continue
                    travel = estimate_travel_minutes(float(r["lat"]), float(r["lng"]), str(p["city"]))
                    avg_prep = int(round(sum(int(d["prep_minutes"]) for d in safe_dishes) / len(safe_dishes)))
                    est_eta = avg_prep + travel
                    candidates.append(
                        {
                            "restaurant_id": r["id"],
                            "name": r["name"],
                            "cuisine": r["cuisine"],
                            "rating": r["rating"],
                            "eta_minutes_estimate": est_eta,
                            "eta_delta_from_target": abs(est_eta - target),
                            "safe_dish_count": len(safe_dishes),
                        }
                    )
                candidates.sort(key=lambda x: (x["eta_delta_from_target"], -x["rating"]))
                suggestions.append(
                    {
                        "participant_id": p["id"],
                        "display_name": p["display_name"],
                        "city": p["city"],
                        "diet": p_diet,
                        "target_eta_minutes_estimate": target,
                        "top_matches": candidates[:3],
                    }
                )
            return {
                "invite_code": invite_code,
                "target_eta_minutes_estimate": target,
                "eta_disclaimer": "ETA alignment uses prep_minutes + estimated city-travel minutes (estimates only).",
                "suggestions": suggestions,
            }

    def host_preview(self, host_user: dict[str, Any], invite_code: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            if str(s_row["host_user_id"]) != host_user["id"]:
                raise ServiceError("Only the host can preview the group order.", 403, "HOST_ONLY")
            conn.execute(
                "UPDATE sync_sessions SET status = 'PREVIEWED', updated_at = ? WHERE id = ?",
                (self.clock.now_iso(), s_row["id"]),
            )
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)

    def host_place_orders(
        self,
        host_user: dict[str, Any],
        invite_code: str,
        user_confirmed: bool = False,
        second_confirmed: bool = False,
    ) -> dict[str, Any]:
        if not user_confirmed:
            raise ServiceError("Host must explicitly confirm before placing Distance Sync orders.", 400, "CONFIRMATION_REQUIRED")

        with self.db.transaction() as conn:
            s_row = self._get_session_row(conn, invite_code)
            if str(s_row["host_user_id"]) != host_user["id"]:
                raise ServiceError("Only the host can place Distance Sync orders.", 403, "HOST_ONLY")
            if str(s_row["status"]) == "PLACED":
                return self._serialize_session(conn, s_row)

            snapshot = self._serialize_session(conn, s_row)
            if not snapshot["all_approved"]:
                raise ServiceError(
                    "All participants must approve the current version before the host can place orders.",
                    409,
                    "APPROVALS_INCOMPLETE",
                )
            if snapshot["requires_double_confirm"] and not second_confirmed:
                raise ServiceError(
                    f"Second explicit confirmation required: {' '.join(snapshot['double_confirm_reasons'])}",
                    409,
                    "DOUBLE_CONFIRMATION_REQUIRED",
                )

            p_rows = conn.execute(
                "SELECT * FROM sync_participants WHERE session_id = ?", (s_row["id"],)
            ).fetchall()
            active_legs = [p for p in p_rows if json.loads(p["items_json"])]
            if not active_legs:
                raise ServiceError("No participants have items to order.", 400, "EMPTY_SYNC_ORDER")

            now_iso = self.clock.now_iso()
            for p in active_legs:
                rest = conn.execute(
                    "SELECT name, is_open, open_hours FROM restaurants WHERE id = ?",
                    (p["restaurant_id"],),
                ).fetchone()
                if rest is None:
                    raise ServiceError("Restaurant missing for participant leg.", 409, "RESTAURANT_MISSING")
                open_now, reason = restaurant_availability(
                    bool(rest["is_open"]), str(rest["open_hours"]), self.clock
                )
                if not open_now:
                    raise ServiceError(
                        f"Cannot place leg for {p['display_name']}: {reason}",
                        409,
                        "RESTAURANT_CLOSED",
                    )

                order_id = f"SYNC-{secrets.token_hex(4).upper()}"
                cfm_id = f"sync_cfm_{secrets.token_urlsafe(10)}"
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
                        p["user_id"],
                        p["restaurant_id"],
                        rest["name"],
                        p["items_json"],
                        p["subtotal_paise"],
                        p["gst_paise"],
                        p["delivery_fee_paise"],
                        p["total_paise"],
                        p["address"],
                        p["city"],
                        p["eta_minutes"],
                        cfm_id,
                        None,
                        now_iso,
                        now_iso,
                    ),
                )
                conn.execute(
                    "UPDATE sync_participants SET order_id = ?, payment_status = CASE WHEN payment_status = 'unpaid' THEN 'requested' ELSE payment_status END, updated_at = ? WHERE id = ?",
                    (order_id, now_iso, p["id"]),
                )

            conn.execute(
                "UPDATE sync_sessions SET status = 'PLACED', updated_at = ? WHERE id = ?",
                (now_iso, s_row["id"]),
            )
            refreshed = conn.execute("SELECT * FROM sync_sessions WHERE id = ?", (s_row["id"],)).fetchone()
            return self._serialize_session(conn, refreshed)
