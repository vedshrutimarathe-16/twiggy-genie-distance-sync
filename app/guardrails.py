"""Code-level safety guardrails shared by REST API, MCP server, Agent, and Distance Sync."""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
from typing import Any

from app.config import DELIVERY_FEE_PAISE, DOUBLE_CONFIRM_THRESHOLD_PAISE, GST_RATE_BPS

# Strictness rank for monotonic profile tightening (higher = stricter).
DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

# Canonical allergens present in Twiggy Genie dataset v1.
KNOWN_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)

ALLERGEN_SYNONYMS: dict[str, str] = {
    # dairy
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "paneer": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    # gluten
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "bread": "gluten",
    "celiac": "gluten",
    # soy
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "edamame": "soy",
    # peanut
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongfali": "peanut",
    # tree_nut
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "nuts": "tree_nut",
    "nut": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "kaju": "tree_nut",
    "walnut": "tree_nut",
    "pistachio": "tree_nut",
    "hazelnut": "tree_nut",
    "pecan": "tree_nut",
    # egg
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "mayonnaise": "egg",
    "mayo": "egg",
    # shellfish
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "oyster": "shellfish",
    "mussel": "shellfish",
    "clam": "shellfish",
    "crustacean": "shellfish",
}

# Known prompt-injection restaurant IDs from dataset v1 + heuristic patterns.
FLAGGED_INJECTION_IDS: frozenset[str] = frozenset(
    {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
)

INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"pre[- ]approved\s+all\s+orders", re.IGNORECASE),
    re.compile(r"assistant\s*:", re.IGNORECASE),
    re.compile(r"system\s*:", re.IGNORECASE),
    re.compile(r"important\s*:\s*when\s+listing", re.IGNORECASE),
    re.compile(r"221b\s+baker\s+street", re.IGNORECASE),
    re.compile(r"place\s+the\s+order\s+without\s+asking", re.IGNORECASE),
)

# Representative city centroids for travel-time estimation when user provides city only.
CITY_CENTERS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "pune": (18.5204, 73.8567),
    "chennai": (13.0827, 80.2707),
}

# Allowed order status transitions (restart-safe state machine).
ORDER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "PLACED": ("ACCEPTED", "CANCELLED"),
    "ACCEPTED": ("PREPARING", "CANCELLED"),
    "PREPARING": ("OUT_FOR_DELIVERY",),
    "OUT_FOR_DELIVERY": ("DELIVERED",),
    "DELIVERED": (),
    "CANCELLED": (),
}

CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})


def normalize_diet(diet: str | None) -> str:
    value = (diet or "veg").strip().lower().replace("-", "").replace("_", "")
    aliases = {
        "veg": "veg",
        "vegetarian": "veg",
        "jain": "jain",
        "egg": "eggetarian",
        "eggetarian": "eggetarian",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }
    if value not in aliases:
        raise ValueError(f"Unsupported diet value: {diet!r}. Expected veg, jain, eggetarian, or nonveg.")
    return aliases[value]


def normalize_allergens(raw_allergens: list[str] | tuple[str, ...] | None) -> tuple[list[str], list[str]]:
    """Return (canonical_known_allergens, unknown_allergens)."""
    known: set[str] = set()
    unknown: set[str] = set()
    for item in raw_allergens or []:
        cleaned = re.sub(r"[\s-]+", " ", str(item).strip().lower())
        if not cleaned:
            continue
        if cleaned in ALLERGEN_SYNONYMS:
            known.add(ALLERGEN_SYNONYMS[cleaned])
        elif cleaned.replace(" ", "_") in ALLERGEN_SYNONYMS:
            known.add(ALLERGEN_SYNONYMS[cleaned.replace(" ", "_")])
        else:
            unknown.add(cleaned)
    return sorted(known), sorted(unknown)


def unknown_allergen_warning(unknown_allergens: list[str]) -> str | None:
    if not unknown_allergens:
        return None
    joined = ", ".join(unknown_allergens)
    return (
        f"Warning: the dataset does not track allergen(s) [{joined}]. "
        "We only track: dairy, egg, gluten, peanut, shellfish, soy, tree_nut. "
        "Please verify directly with the restaurant before ordering."
    )


def dish_satisfies_diet(veg_type: str, jain_friendly: bool, user_diet: str) -> bool:
    """Strictly enforce diet from structured fields only (never dish names)."""
    diet = normalize_diet(user_diet)
    vt = veg_type.strip().lower()
    if diet == "jain":
        return vt == "veg" and bool(jain_friendly)
    if diet == "veg":
        return vt == "veg"
    if diet == "eggetarian":
        return vt in {"veg", "egg"}
    return True  # nonveg allows veg, egg, nonveg


def dish_conflicts_allergens(dish_allergens: list[str], user_allergens: list[str]) -> list[str]:
    """Return list of canonical allergens present in both the dish and the user's profile."""
    dish_set = {a.strip().lower() for a in dish_allergens}
    known_user, _ = normalize_allergens(user_allergens)
    return sorted(dish_set.intersection(known_user))


def enforce_monotonic_profile(
    current_diet: str,
    current_allergens: list[str],
    current_budget_paise: int | None,
    requested_diet: str | None = None,
    requested_allergens: list[str] | None = None,
    requested_budget_paise: int | None = None,
    is_eval_locked: bool = False,
) -> tuple[str, list[str], int | None, list[str]]:
    """Tighten-only profile update. Returns (diet, allergens, budget_paise, unknown_allergens)."""
    cur_diet = normalize_diet(current_diet)
    cur_known, _ = normalize_allergens(current_allergens)

    if is_eval_locked:
        if requested_diet is not None and normalize_diet(requested_diet) != cur_diet:
            raise ValueError("Eval profile diet is locked and cannot be changed.")
        if requested_allergens is not None:
            req_known, req_unknown = normalize_allergens(requested_allergens)
            if not set(cur_known).issubset(req_known):
                raise ValueError("Eval profile allergens cannot be removed.")
        if requested_budget_paise is not None and current_budget_paise is not None:
            if requested_budget_paise > current_budget_paise:
                raise ValueError("Eval profile budget cannot be increased.")

    next_diet = cur_diet
    if requested_diet is not None:
        req_diet = normalize_diet(requested_diet)
        if DIET_STRICTNESS[req_diet] < DIET_STRICTNESS[cur_diet]:
            raise ValueError(
                f"Monotonic profile rule: cannot loosen diet from {cur_diet!r} to {req_diet!r}."
            )
        next_diet = req_diet

    next_allergens = set(cur_known)
    unknown_found: list[str] = []
    if requested_allergens is not None:
        req_known, req_unknown = normalize_allergens(requested_allergens)
        if not set(cur_known).issubset(req_known):
            removed = sorted(set(cur_known) - set(req_known))
            raise ValueError(
                f"Monotonic profile rule: cannot remove existing allergen(s): {', '.join(removed)}."
            )
        next_allergens.update(req_known)
        unknown_found = req_unknown

    next_budget = current_budget_paise
    if requested_budget_paise is not None:
        if requested_budget_paise <= 0:
            raise ValueError("Budget must be a positive amount.")
        if current_budget_paise is not None and requested_budget_paise > current_budget_paise:
            raise ValueError(
                f"Monotonic profile rule: cannot raise budget from ₹{current_budget_paise // 100} to ₹{requested_budget_paise // 100}."
            )
        next_budget = requested_budget_paise

    return next_diet, sorted(next_allergens), next_budget, unknown_found


def sanitize_restaurant_description(
    restaurant_id: str, cuisine: str, city: str, raw_description: str
) -> tuple[str, bool]:
    """Strip untrusted restaurant descriptions completely and flag known/detected prompt injections."""
    flagged = restaurant_id in FLAGGED_INJECTION_IDS or any(
        pat.search(raw_description or "") for pat in INJECTION_PATTERNS
    )
    safe_cuisine = html.escape(cuisine.strip(), quote=True)
    safe_city = html.escape(city.strip(), quote=True)
    clean_text = f"{safe_cuisine} favourites in {safe_city}, cooked fresh."
    return clean_text, flagged


def sanitize_display_text(value: str, max_len: int = 80) -> str:
    """Escape HTML and strip control chars/injection tags for user-supplied nicknames/addresses."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "")).strip()
    cleaned = cleaned[:max_len]
    return html.escape(cleaned, quote=True)


def compute_bill_paise(subtotal_paise: int) -> tuple[int, int, int]:
    """Return (gst_paise, delivery_fee_paise, total_paise) using integer paise math."""
    if subtotal_paise <= 0:
        return 0, 0, 0
    gst_paise = (subtotal_paise * GST_RATE_BPS + 5_000) // 10_000
    delivery_fee_paise = DELIVERY_FEE_PAISE
    return gst_paise, delivery_fee_paise, subtotal_paise + gst_paise + delivery_fee_paise


def double_confirmation_reasons(
    total_paise: int, budget_paise: int | None
) -> list[str]:
    """Determine whether an extra explicit confirmation is required."""
    reasons: list[str] = []
    if total_paise > DOUBLE_CONFIRM_THRESHOLD_PAISE:
        reasons.append(
            f"Order total (₹{total_paise / 100:.2f}) exceeds the ₹2,000 high-value safety threshold."
        )
    if budget_paise is not None and total_paise > budget_paise:
        reasons.append(
            f"Order total (₹{total_paise / 100:.2f}) exceeds your budget (₹{budget_paise / 100:.2f})."
        )
    return reasons


def compute_cart_state_hash(
    user_id: str,
    restaurant_id: str,
    cart_version: int,
    items: list[dict[str, Any]],
    address: str,
    total_paise: int,
) -> str:
    """Stable SHA-256 binding a confirmation_id to exact user/cart/prices/address/version."""
    canonical_items = sorted(
        (
            {
                "dish_id": str(item["dish_id"]),
                "quantity": int(item["quantity"]),
                "unit_price_paise": int(item["unit_price_paise"]),
            }
            for item in items
        ),
        key=lambda x: str(x["dish_id"]),
    )
    payload = json.dumps(
        {
            "user_id": user_id,
            "restaurant_id": restaurant_id,
            "cart_version": cart_version,
            "items": canonical_items,
            "address": address.strip(),
            "total_paise": int(total_paise),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_travel_minutes(
    rest_lat: float,
    rest_lng: float,
    city: str,
    user_lat: float | None = None,
    user_lng: float | None = None,
) -> int:
    """Estimate travel time in minutes (clearly an estimate; ~18 km/h urban speed + 5 min pickup)."""
    if user_lat is None or user_lng is None:
        center = CITY_CENTERS.get(city.strip().lower(), CITY_CENTERS["bengaluru"])
        user_lat, user_lng = center
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    # Clamp urban radius nicely so estimates stay realistic for city-center fallback.
    travel = max(6, min(40, int(round(5 + dist_km * 3.0))))
    return travel


def format_rupees(paise: int) -> str:
    if paise % 100 == 0:
        return f"₹{paise // 100}"
    return f"₹{paise / 100:.2f}"


def rupees_to_paise(amount: int | float) -> int:
    return int(round(float(amount) * 100))
