"""Auto-fetch, SHA-256 verification, sanitization, and idempotent SQLite seeding."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import httpx

from app.config import Settings
from app.db import Database
from app.guardrails import sanitize_restaurant_description


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _find_dataset_root(dataset_dir: Path) -> Path | None:
    if (dataset_dir / "restaurants.json").is_file() and (dataset_dir / "dishes.json").is_file():
        return dataset_dir
    nested = dataset_dir / "twiggy_genie_v1"
    if (nested / "restaurants.json").is_file() and (nested / "dishes.json").is_file():
        return nested
    for path in dataset_dir.rglob("restaurants.json"):
        if (path.parent / "dishes.json").is_file():
            return path.parent
    return None


def ensure_dataset_files(settings: Settings) -> Path:
    """Return directory containing restaurants.json and dishes.json, downloading if absent."""
    existing = _find_dataset_root(settings.dataset_dir)
    if existing is not None:
        return existing

    settings.dataset_dir.mkdir(parents=True, exist_ok=True)
    zip_path = settings.dataset_dir.parent / "twiggy_genie_v1.zip"

    if not zip_path.is_file():
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            response = client.get(settings.dataset_url)
            response.raise_for_status()
            zip_path.write_bytes(response.content)

    if settings.dataset_sha256:
        actual = _sha256_file(zip_path)
        if actual != settings.dataset_sha256:
            raise RuntimeError(
                f"Dataset SHA-256 mismatch! Expected {settings.dataset_sha256}, got {actual}."
            )

    with zipfile.ZipFile(zip_path, "r") as zf:
        # Guard against zip-slip path traversal
        root = settings.dataset_dir.resolve()
        for member in zf.namelist():
            target = (root / member).resolve()
            if not str(target).startswith(str(root)):
                raise RuntimeError(f"Unsafe path in dataset archive: {member}")
        zf.extractall(settings.dataset_dir)

    found = _find_dataset_root(settings.dataset_dir)
    if found is None:
        raise RuntimeError("Dataset extracted, but restaurants.json / dishes.json not found.")
    return found


def seed_database(db: Database, settings: Settings) -> tuple[int, int]:
    """Idempotently seed 120 restaurants and 3,000 dishes using integer paise and sanitized text."""
    with db.connection() as conn:
        r_count = int(conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0])
        d_count = int(conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0])
        if r_count == 120 and d_count == 3000:
            return r_count, d_count

    dataset_root = ensure_dataset_files(settings)
    restaurants = json.loads((dataset_root / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_root / "dishes.json").read_text(encoding="utf-8"))

    with db.transaction() as conn:
        for r in restaurants:
            clean_desc, flagged = sanitize_restaurant_description(
                restaurant_id=str(r["id"]),
                cuisine=str(r["cuisine"]),
                city=str(r["city"]),
                raw_description=str(r.get("description", "")),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO restaurants
                    (id, name, city, cuisine, description, injection_flagged, lat, lng, rating, open_hours, is_open, price_band)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(r["id"]),
                    str(r["name"]),
                    str(r["city"]),
                    str(r["cuisine"]),
                    clean_desc,
                    1 if flagged else 0,
                    float(r["lat"]),
                    float(r["lng"]),
                    float(r["rating"]),
                    str(r["open_hours"]),
                    1 if r["is_open"] else 0,
                    int(r["price_band"]),
                ),
            )

        for d in dishes:
            price_paise = int(round(float(d["price"]) * 100))
            allergens = sorted({str(a).strip().lower() for a in d.get("allergens", []) if str(a).strip()})
            conn.execute(
                """
                INSERT OR REPLACE INTO dishes
                    (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens_json, price_paise, prep_minutes, rating)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(d["id"]),
                    str(d["restaurant_id"]),
                    str(d["name"]),
                    str(d["veg_type"]),
                    1 if d.get("jain_friendly") else 0,
                    int(d["spice_level"]),
                    json.dumps(allergens),
                    price_paise,
                    int(d["prep_minutes"]),
                    float(d["rating"]),
                ),
            )

        r_total = int(conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0])
        d_total = int(conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0])
    return r_total, d_total
