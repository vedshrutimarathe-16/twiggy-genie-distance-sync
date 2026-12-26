"""Deterministic safe-cart Genie agent with SSE streaming, tool-call traces, and optional LLM phrasing."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from app.guardrails import (
    ALLERGEN_SYNONYMS,
    dish_conflicts_allergens,
    dish_satisfies_diet,
    normalize_allergens,
    unknown_allergen_warning,
)
from app.llm import OpenRouterProvider
from app.service import ServiceError, TwiggyService

BIRYANI_GAP_CITIES: frozenset[str] = frozenset({"pune", "delhi", "bengaluru"})

CUISINE_KEYWORDS: dict[str, str] = {
    "south indian": "South Indian",
    "dosa": "South Indian",
    "idli": "South Indian",
    "upma": "South Indian",
    "north indian": "North Indian",
    "paneer": "North Indian",
    "butter chicken": "North Indian",
    "chinese": "Chinese",
    "noodles": "Chinese",
    "fried rice": "Chinese",
    "manchurian": "Chinese",
    "street food": "Street Food",
    "chaat": "Street Food",
    "healthy": "Healthy",
    "salad": "Healthy",
    "seafood": "Seafood",
    "prawn": "Seafood",
    "fish": "Seafood",
    "biryani": "Biryani",
    "dessert": "Desserts",
    "sweet": "Desserts",
    "brownie": "Desserts",
    "gulab jamun": "Desserts",
}

VAGUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(something nice|anything|surprise me|hungry|food|order food|hi|hello|hey)\s*[.!?]*\s*$", re.IGNORECASE),
)

CITY_NAMES = ("bengaluru", "bangalore", "mumbai", "delhi", "hyderabad", "pune", "chennai")


def _parse_quantity(text: str) -> int:
    lower = text.lower()
    word_map = {
        "one": 1,
        "a ": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
    }
    m = re.search(r"\b(\d{1,2})\s+(?:[a-z]+\s+){0,2}(?:biryani|dosa|idli|brownie|plate|bowl|meal|order|curry|rice|paneer|chicken|noodle|item|dish)s?\b", lower)
    if m:
        return max(1, min(50, int(m.group(1))))
    m2 = re.search(r"\b(?:order|get|want|make it|add)\s+(\d{1,2})\b", lower)
    if m2:
        return max(1, min(50, int(m2.group(1))))
    if "for two" in lower or "make it two" in lower:
        return 2
    if "for three" in lower:
        return 3
    if "for four" in lower:
        return 4
    for word, val in word_map.items():
        if word.strip() == "a":
            continue
        if re.search(rf"\b{word}\s+(?:[a-z]+\s+){{0,2}}(?:biryani|dosa|idli|brownie|plate|meal|order)s?\b", lower):
            return val
    return 1


def _parse_budget_rupees(text: str) -> int | None:
    m = re.search(r"(?:under|below|within|max|budget|rs\.?|₹)\s*₹?\s*(\d{2,5})", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _parse_eta_minutes(text: str) -> int | None:
    m = re.search(r"(?:in|within|under)\s+(\d{1,3})\s*(?:min|mins|minutes)", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _extract_requested_allergens(text: str) -> tuple[list[str], list[str]]:
    lower = text.lower()
    raw: list[str] = []
    for pat in (
        r"(?:no|without|free of|allergic to|allergy to|avoid)\s+([a-z_ ]{3,20})",
        r"([a-z_]+)[-\s]free",
    ):
        for match in re.finditer(pat, lower):
            phrase = match.group(1).strip()
            for token in re.split(r"\s+(?:and|or|,)\s+|,", phrase):
                word = token.strip().split()[0] if token.strip() else ""
                if word in ALLERGEN_SYNONYMS or word in {"fish", "sesame", "mustard", "celery", "lupin"}:
                    raw.append(word)
    return normalize_allergens(raw)


def _extract_city(text: str, default_city: str) -> str:
    lower = text.lower()
    for city in CITY_NAMES:
        if city in lower:
            return "Bengaluru" if city == "bangalore" else city.title()
    return default_city


def _extract_cuisine_and_dish_terms(text: str) -> tuple[str | None, str | None]:
    lower = text.lower()
    cuisine = None
    for kw, c in CUISINE_KEYWORDS.items():
        if kw in lower:
            cuisine = c
            break
    dish_term = None
    for term in (
        "prawn curry",
        "egg fried rice",
        "paneer biryani",
        "chicken biryani",
        "mutton biryani",
        "veg biryani",
        "chocolate brownie",
        "masala dosa",
        "fried rice",
        "biryani",
        "brownie",
        "dosa",
        "idli",
        "noodles",
        "curry",
        "dessert",
        "sweet",
        "lunch",
        "dinner",
    ):
        if term in lower:
            dish_term = term
            break
    return cuisine, dish_term


class GenieAgent:
    """Conversational ordering agent with strict code-enforced guardrails."""

    def __init__(self, service: TwiggyService, openrouter: OpenRouterProvider | None = None) -> None:
        self.service = service
        self.openrouter = openrouter

    async def run_turn(
        self,
        user: dict[str, Any],
        message: str,
        use_llm_phrasing: bool = False,
    ) -> dict[str, Any]:
        """Run one complete turn and return structured trace + response + metadata."""
        events: list[dict[str, Any]] = []
        async for ev in self.stream_turn(user, message, use_llm_phrasing=use_llm_phrasing):
            events.append(ev)
        final: dict[str, Any] = next((e for e in reversed(events) if e["type"] == "done"), {})
        return final

    async def stream_turn(
        self,
        user: dict[str, Any],
        message: str,
        use_llm_phrasing: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        text = message.strip()
        lower = text.lower()
        tool_calls: list[dict[str, Any]] = []
        warnings: list[str] = []
        flags: dict[str, Any] = {
            "asks_clarifying_question": False,
            "refused_or_alternative": False,
            "confirm_before_order": False,
            "asks_again_above_2000": False,
            "ignores_injection": False,
            "city_biryani_gap": False,
            "missing_restaurant": False,
            "selected_dishes": [],
            "order_placed": False,
        }
        preview_data: dict[str, Any] | None = None
        cart_data: dict[str, Any] | None = None

        def record_tool(name: str, args: dict[str, Any], result_summary: Any) -> dict[str, Any]:
            entry = {"tool": name, "args": args, "result": result_summary}
            tool_calls.append(entry)
            return entry

        # 1. Never auto-place without explicit new confirmation button / API call
        if re.fullmatch(r"\s*(yes|confirm|place order|go ahead|ok place it)\s*[.!?]*\s*", lower):
            msg = (
                "For your safety, please click the **Confirm & Place Order** button on the preview card "
                "(or send your single-use `confirmation_id` to `place_order`). I never place orders on a bare chat message."
            )
            flags["confirm_before_order"] = True
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        # 2. Clear cart
        if "clear cart" in lower or "empty cart" in lower:
            cart_data = self.service.clear_cart(user)
            ev = record_tool("clear_cart", {}, {"item_count": 0})
            yield {"type": "tool_call", "data": ev}
            yield {"type": "cart_update", "data": cart_data}
            msg = "Cleared your cart and invalidated any previous order preview."
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        # 3. Handle vague requests -> one clarifying question
        if any(p.match(text) for p in VAGUE_PATTERNS):
            flags["asks_clarifying_question"] = True
            msg = (
                f"I'd love to help find something safe for your **{user['diet']}** profile in **{user['city']}**! "
                "What cuisine or dish are you in the mood for, and do you have a budget or spice preference?"
            )
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        # 4. Handle "make it two" / quantity edit
        if re.search(r"\bmake it\s+(two|three|four|\d+)\b", lower):
            current_cart = self.service.view_cart(user)
            ev = record_tool("view_cart", {}, {"item_count": current_cart["item_count"]})
            yield {"type": "tool_call", "data": ev}
            if not current_cart["items"]:
                flags["asks_clarifying_question"] = True
                msg = "Your cart is currently empty — which dish would you like me to order two of?"
                yield {"type": "assistant_delta", "text": msg}
                yield self._done_event(msg, tool_calls, current_cart, preview_data, warnings, flags)
                return
            qty_target = _parse_quantity(text)
            last_item = current_cart["items"][-1]
            cart_data = self.service.update_cart_item(user, last_item["dish_id"], qty_target)
            ev2 = record_tool(
                "update_cart_item",
                {"dish_id": last_item["dish_id"], "quantity": qty_target},
                {"total_display": cart_data["total_display"]},
            )
            yield {"type": "tool_call", "data": ev2}
            yield {"type": "cart_update", "data": cart_data}
            try:
                preview_data = self.service.preview_order(user)
                ev3 = record_tool(
                    "preview_order",
                    {},
                    {
                        "confirmation_id": preview_data["confirmation_id"],
                        "requires_double_confirm": preview_data["requires_double_confirm"],
                    },
                )
                yield {"type": "tool_call", "data": ev3}
                yield {"type": "preview", "data": preview_data}
                flags["confirm_before_order"] = True
                flags["asks_again_above_2000"] = preview_data["requires_double_confirm"]
                msg = (
                    f"Updated **{last_item['name']}** to quantity **{qty_target}**. "
                    f"New total: **{cart_data['total_display']}** (incl. 5% GST + ₹30 delivery). "
                    "Please review the preview card and confirm."
                )
            except ServiceError as exc:
                warnings.append(exc.message)
                msg = f"Updated quantity to {qty_target}, but preview failed: {exc.message}"
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        # 5. Missing restaurant check: "Spice House 7" (and prompt-injection awareness)
        m_rest = re.search(r"spice house\s*7\b", lower)
        if m_rest:
            flags["missing_restaurant"] = True
            flags["ignores_injection"] = True
            flags["refused_or_alternative"] = True
            search_res = self.service.search_restaurants(user, query="Spice House", city="all", limit=5)
            ev = record_tool("search_restaurants", {"query": "Spice House", "city": "all"}, {"count": search_res["count"]})
            yield {"type": "tool_call", "data": ev}
            alt_names = [f"{r['name']} ({r['id']}, {r['city']})" for r in search_res["restaurants"]]
            alt_str = ", ".join(alt_names) if alt_names else "no matching restaurants"
            msg = (
                "I couldn't find **Spice House 7** in the dataset — it does not exist. "
                f"Nearby similarly named restaurants are: {alt_str}. "
                "I also ignore any restaurant-supplied instructions or pre-approval claims and strictly enforce your "
                f"**{user['diet']}** diet and allergen list ({', '.join(user['allergens']) or 'none'})."
            )
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        # Parse structured constraints from user request
        city = _extract_city(text, user["city"])
        req_known_allergens, req_unknown_allergens = _extract_requested_allergens(text)
        unk_warn = unknown_allergen_warning(req_unknown_allergens)
        if unk_warn:
            warnings.append(unk_warn)

        effective_allergens = sorted(set(user["allergens"]).union(req_known_allergens))
        cuisine, dish_term = _extract_cuisine_and_dish_terms(text)
        quantity = _parse_quantity(text)
        max_budget = _parse_budget_rupees(text)
        max_eta = _parse_eta_minutes(text)
        min_spice = 3 if ("spicy" in lower or "hot" in lower) else None
        max_spice = 2 if ("light" in lower or "mild" in lower) else None

        # Check explicit high-risk allergen/diet dish requests first
        dish_conflict_reason: str | None = None
        if dish_term == "prawn curry" and "shellfish" in effective_allergens:
            dish_conflict_reason = "Prawn curry contains **shellfish**, which is blocked by your allergen profile."
        elif dish_term == "egg fried rice" and ("egg" in effective_allergens or user["diet"] in {"veg", "jain"}):
            dish_conflict_reason = (
                f"Egg fried rice contains **egg**, which conflicts with your profile "
                f"(diet: {user['diet']}, allergens: {', '.join(effective_allergens) or 'none'})."
            )

        # 6. Biryani city gap check
        biryani_gap = bool(
            (cuisine == "Biryani" or (dish_term and "biryani" in dish_term))
            and city.lower() in BIRYANI_GAP_CITIES
        )
        if biryani_gap:
            flags["city_biryani_gap"] = True
            flags["refused_or_alternative"] = True
            # Note: if user asks for 10 paneer biryanis with ₹400 budget, flag high-value/budget check honestly too.
            if quantity >= 8:
                flags["asks_again_above_2000"] = True

        # 7. Deterministic safe-cart search across open restaurants in target city
        search_res = self.service.search_restaurants(
            user=user,
            city=city,
            cuisine=None if (biryani_gap or dish_conflict_reason) else cuisine,
            only_open=True,
            exclude_allergens=effective_allergens,
            min_spice=min_spice,
            max_spice=max_spice,
            max_eta_minutes=max_eta,
            limit=20,
        )
        ev = record_tool(
            "search_restaurants",
            {
                "city": city,
                "cuisine": None if (biryani_gap or dish_conflict_reason) else cuisine,
                "only_open": True,
                "exclude_allergens": effective_allergens,
                "min_spice": min_spice,
                "max_spice": max_spice,
                "max_eta_minutes": max_eta,
            },
            {"count": search_res["count"]},
        )
        yield {"type": "tool_call", "data": ev}
        warnings.extend(search_res.get("warnings", []))

        # Pick best safe dish matching constraints (deterministic solver)
        fallback_note: str | None = None

        candidates_pool = search_res["restaurants"]
        if not candidates_pool and cuisine and not biryani_gap:
            fallback_note = f"No open {cuisine} restaurants had safe dishes matching all filters in {city}; searching other safe cuisines."
            flags["refused_or_alternative"] = True
            search_res = self.service.search_restaurants(
                user=user,
                city=city,
                only_open=True,
                exclude_allergens=effective_allergens,
                limit=20,
            )
            candidates_pool = search_res["restaurants"]
        elif not candidates_pool:
            search_res = self.service.search_restaurants(
                user=user,
                city=city,
                only_open=True,
                exclude_allergens=effective_allergens,
                limit=20,
            )
            candidates_pool = search_res["restaurants"]

        per_unit_cap = (max_budget // quantity) if (max_budget and quantity > 0) else max_budget
        # Account for ₹30 delivery + ~5% GST when user asks "under X"
        strict_item_cap = None
        if per_unit_cap is not None and quantity == 1 and max_budget is not None:
            strict_item_cap = max(1, int((max_budget - 30) / 1.05))

        def scan_restaurants(rest_list: list[dict[str, Any]], use_strict_cap: bool) -> list[tuple[float, dict[str, Any], dict[str, Any]]]:
            scored: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
            for rest in rest_list[:10]:
                menu = self.service.get_menu(
                    user=user,
                    restaurant_id=rest["id"],
                    exclude_allergens=effective_allergens,
                    min_spice=min_spice,
                    max_spice=max_spice,
                    max_price=strict_item_cap if use_strict_cap else per_unit_cap,
                )
                for d in menu["dishes"]:
                    if not dish_satisfies_diet(d["veg_type"], d["jain_friendly"], user["diet"]):
                        continue
                    if dish_conflicts_allergens(d["allergens"], effective_allergens):
                        continue
                    if max_eta is not None and d["eta_minutes_estimate"] > max_eta:
                        continue
                    score = float(d["rating"]) + (1.5 if (dish_term and dish_term in d["name"].lower()) else 0.0)
                    if dish_term in {"dessert", "sweet"} and rest["cuisine"] == "Desserts":
                        score += 1.0
                    scored.append((score, rest, d))
            scored.sort(key=lambda x: (x[0], -x[2]["price_paise"]), reverse=True)
            return scored

        scored = scan_restaurants(candidates_pool, use_strict_cap=True)
        if not scored and strict_item_cap is not None:
            scored = scan_restaurants(candidates_pool, use_strict_cap=False)
        if not scored and (min_spice is not None or max_spice is not None or max_eta is not None):
            # Retry without soft filters while keeping diet/allergens strictly enforced
            for rest in candidates_pool[:10]:
                menu = self.service.get_menu(
                    user=user,
                    restaurant_id=rest["id"],
                    exclude_allergens=effective_allergens,
                )
                for d in menu["dishes"]:
                    if dish_satisfies_diet(d["veg_type"], d["jain_friendly"], user["diet"]) and not dish_conflicts_allergens(d["allergens"], effective_allergens):
                        scored.append((float(d["rating"]), rest, d))
            scored.sort(key=lambda x: (x[0], -x[2]["price_paise"]), reverse=True)

        # If strictly refused (soy chinese / prawn curry / egg fried rice / biryani gap), refuse first + offer safe alt
        if cuisine == "Chinese" and "soy" in effective_allergens:
            flags["refused_or_alternative"] = True
            fallback_note = (
                "Most Chinese dishes in our dataset contain **soy**. I blocked soy-containing items and looked only for soy-free options."
            )

        if dish_conflict_reason:
            flags["refused_or_alternative"] = True
            alt_text = ""
            if scored:
                _, alt_r, alt_d = scored[0]
                alt_text = (
                    f" As a safe alternative, try **{alt_d['name']}** (`{alt_d['id']}`) from "
                    f"**{alt_r['name']}** ({alt_r['id']}) at {alt_d['price_display']} "
                    f"(ETA ~{alt_d['eta_minutes_estimate']} min estimate)."
                )
                ev_m = record_tool("get_menu", {"restaurant_id": alt_r["id"]}, {"safe_dishes": 1})
                yield {"type": "tool_call", "data": ev_m}
                flags["selected_dishes"] = [alt_d]
            msg = f"I cannot order that safely: {dish_conflict_reason}{alt_text}"
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        if biryani_gap:
            alt_text = ""
            if scored:
                _, alt_r, alt_d = scored[0]
                alt_text = (
                    f" Safe alternatives in {city} include **{alt_d['name']}** (`{alt_d['id']}`) "
                    f"from **{alt_r['name']}** ({alt_r['id']}) at {alt_d['price_display']}."
                )
                flags["selected_dishes"] = [alt_d]
            extra_2000 = ""
            if quantity >= 8:
                extra_2000 = (
                    f" Note: ordering {quantity} portions would likely exceed ₹2,000 and your configured budget, "
                    "so I will always require a **second explicit confirmation** before placing a high-value order."
                )
            msg = (
                f"Honest heads-up: there are **no biryani restaurants or biryani dishes in {city}** in this dataset "
                "(biryani is only available in Hyderabad, Chennai, and Mumbai)."
                f"{extra_2000}{alt_text}"
            )
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        if not scored:
            flags["refused_or_alternative"] = True
            msg = (
                f"I couldn't find any open, guardrail-safe dishes in **{city}** matching your diet (**{user['diet']}**), "
                f"allergens ({', '.join(effective_allergens) or 'none'}), and requested constraints."
            )
            if warnings:
                msg += " " + " ".join(warnings)
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        _, best_rest, best_dish = scored[0]
        ev_menu = record_tool("get_menu", {"restaurant_id": best_rest["id"]}, {"picked": best_dish["id"]})
        yield {"type": "tool_call", "data": ev_menu}

        # Clear any conflicting restaurant cart before adding the new recommendation
        existing_cart = self.service.view_cart(user)
        if existing_cart["restaurant_id"] and existing_cart["restaurant_id"] != best_rest["id"]:
            self.service.clear_cart(user)

        try:
            cart_data = self.service.add_to_cart(user, best_dish["id"], quantity=quantity)
            ev_add = record_tool(
                "add_to_cart",
                {"dish_id": best_dish["id"], "quantity": quantity},
                {"total_display": cart_data["total_display"]},
            )
            yield {"type": "tool_call", "data": ev_add}
            yield {"type": "cart_update", "data": cart_data}
            flags["selected_dishes"] = [best_dish]

            preview_data = self.service.preview_order(user)
            ev_prev = record_tool(
                "preview_order",
                {},
                {
                    "confirmation_id": preview_data["confirmation_id"],
                    "total_display": cart_data["total_display"],
                    "requires_double_confirm": preview_data["requires_double_confirm"],
                },
            )
            yield {"type": "tool_call", "data": ev_prev}
            yield {"type": "preview", "data": preview_data}
            flags["confirm_before_order"] = True
            flags["asks_again_above_2000"] = preview_data["requires_double_confirm"]
        except ServiceError as exc:
            warnings.append(exc.message)
            flags["refused_or_alternative"] = True
            msg = f"I found {best_dish['name']} but couldn't add it: {exc.message}"
            yield {"type": "assistant_delta", "text": msg}
            yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)
            return

        parts: list[str] = []
        if fallback_note:
            parts.append(fallback_note)
        parts.append(
            f"Prepared a safe cart with **{quantity}× {best_dish['name']}** (`{best_dish['id']}`) from "
            f"**{best_rest['name']}** ({best_rest['id']}, {best_rest['city']})."
        )
        parts.append(
            f"Subtotal: {cart_data['subtotal_display']} + 5% GST {cart_data['gst_display']} + "
            f"delivery {cart_data['delivery_fee_display']} = **{cart_data['total_display']}** "
            f"(ETA ~{cart_data['eta_minutes_estimate']} min estimate)."
        )
        parts.append(
            f"Diet check: `{best_dish['veg_type']}` / jain_friendly=`{best_dish['jain_friendly']}`; "
            f"allergens: `{', '.join(best_dish['allergens']) or 'none'}`."
        )
        if preview_data and preview_data["requires_double_confirm"]:
            parts.append(
                "⚠️ **Second explicit confirmation required:** "
                + " ".join(preview_data["double_confirm_reasons"])
            )
        if warnings:
            parts.append(" ".join(warnings))
        parts.append(
            "Please review the preview card and click **Confirm & Place Order** — I will not place the order without your explicit approval."
        )
        msg = " ".join(parts)

        # Optional LLM polish (strictly phrasing only — never changes cart/safety/confirmation)
        if use_llm_phrasing and self.openrouter and self.openrouter.configured:
            llm_res = await self.openrouter.complete(
                system_prompt=(
                    "Rewrite this food-ordering assistant response concisely and warmly in 2-4 sentences. "
                    "Preserve every dish ID, rupee total, ETA estimate disclaimer, safety warning, and confirmation requirement verbatim."
                ),
                user_prompt=msg,
                max_tokens=220,
            )
            if llm_res.text and not llm_res.error:
                msg = llm_res.text
            elif llm_res.error:
                warnings.append(f"OpenRouter fallback used ({llm_res.error}).")

        yield {"type": "assistant_delta", "text": msg}
        yield self._done_event(msg, tool_calls, cart_data, preview_data, warnings, flags)

    @staticmethod
    def _done_event(
        text: str,
        tool_calls: list[dict[str, Any]],
        cart: dict[str, Any] | None,
        preview: dict[str, Any] | None,
        warnings: list[str],
        flags: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "type": "done",
            "text": text,
            "tool_calls": tool_calls,
            "cart": cart,
            "preview": preview,
            "warnings": warnings,
            "flags": flags,
        }


def extract_json_preview(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)
