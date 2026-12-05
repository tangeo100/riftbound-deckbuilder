#!/usr/bin/env python3
"""Fetch Riftbound card data from the Riftcodex open API.

Usage:
    python fetch_cards.py                  # fetch all configured sets
    python fetch_cards.py --set origins    # fetch a specific set only
    python fetch_cards.py --raw-only       # save raw JSON, skip normalization
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from dataclasses import asdict

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

from config import RIFTCODEX_API_BASE, ensure_dirs
from data.models import Card, RawCard, SetInfo, load_cards_jsonl, save_cards_jsonl


# ---------------------------------------------------------------------------
# API client
# ---------------------------------------------------------------------------

class RiftcodexClient:
    """Thin wrapper around the Riftcodex REST API."""

    def __init__(self, base_url: str = RIFTCODEX_API_BASE):
        self.base = base_url.rstrip("/")

    def _get(self, endpoint: str) -> Any:
        if requests is None:
            raise RuntimeError("The 'requests' library is required. Run: pip install requests")
        url = f"{self.base}/{endpoint.lstrip('/')}"
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def fetch_all_cards(self) -> dict[str, Any]:
        """Return the full card collection as returned by the API."""
        return self._get("card")

    def fetch_cards_by_set(self, set_key: str) -> dict[str, Any]:
        """Fetch cards for a specific set. Endpoint may vary by provider."""
        # Riftcodex exposes set-level endpoints; adjust if the API differs.
        raw = self.fetch_all_cards()
        if isinstance(raw, list):
            return [c for c in raw if (c.get("set") or "").lower() == set_key.lower()]
        # If it's a dict keyed by card id, filter values.
        cards = self._extract_cards(raw)
        return [c for c in cards if (c.get("set") or "").lower() == set_key.lower()]

    @staticmethod
    def _extract_cards(raw: Any) -> list[dict]:
        """Safely extract the card array from various API response shapes."""
        if isinstance(raw, list):
            return raw
        # Try common envelope keys.
        for key in ("data", "cards", "results"):
            val = raw.get(key)
            if isinstance(val, list):
                return val
        # Maybe the dict itself is keyed by card id.
        return list(raw.values())

    def fetch_legends(self) -> list[dict]:
        """Fetch all legend entries."""
        try:
            return self._get("legend")
        except Exception as e:
            print(f"Warning: legends endpoint not available ({e}). "
                  "Legend-to-champion mappings will be inferred from card data.", file=sys.stderr)
            return []


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

def normalize_raw(raw: dict[str, Any], set_key: str) -> RawCard:
    """Map a raw API card object to our normalized RawCard schema."""
    # Riftcodex field names — adapt as we verify the real response.
    name = raw.get("name", "")
    type_ = raw.get("type", raw.get("cardType", "unknown")).lower()

    domains: list[str] = []
    dom = raw.get("domains") or raw.get("domain") or raw.get("tags") or []
    if isinstance(dom, str):
        domains = [dom]
    elif isinstance(dom, list):
        domains = [str(d) for d in dom]

    cost = raw.get("cost")
    might = raw.get("might") or raw.get("strength") or raw.get("power")
    if cost is not None:
        try:
            cost = int(cost)
        except (TypeError, ValueError):
            cost = None
    if might is not None:
        try:
            might = int(might)
        except (TypeError, ValueError):
            might = None

    return RawCard(
        id=raw.get("id", ""),
        name=name,
        type=type_,
        set=set_key,
        cost=cost,
        might=might,
        domains=domains,
    )


def raw_to_card(raw: RawCard) -> Card:
    """Promote a RawCard (pre-normalization) to a Card (final normalized form)."""
    return Card(
        id=raw.id,
        name=raw.name,
        type=raw.type,
        set=raw.set,
        domains=raw.domains,
        cost=raw.cost,
        might=raw.might,
    )


# ---------------------------------------------------------------------------
# Fetch orchestration
# ---------------------------------------------------------------------------

def fetch_and_save(set_keys: list[str] | None = None, raw_only: bool = False) -> dict[str, list[Card]]:
    """Fetch card data for the given sets and persist to disk.
    
    Stores each set's cards in its own directory under raw/ and normalized/.
    Returns a dict mapping set_key -> list of normalized Card objects.
    """
    from config import CARDS_JSONL, RAW_DIR, SETS_JSON, ensure_dirs
    ensure_dirs()

    client = RiftcodexClient()

    if set_keys is None:
        from config import TARGET_SETS
        set_keys = TARGET_SETS

    sets_data: dict[str, list[Card]] = {}
    sets_info: dict[str, SetInfo] = {}

    for set_key in set_keys:
        # Create set-specific directory under raw/
        set_raw_dir = RAW_DIR / set_key
        set_raw_dir.mkdir(parents=True, exist_ok=True)
        
        # Create set-specific directory under normalized/
        set_normalized_dir = NORMALIZED_DIR / set_key

        # Set paths for this specific set
        set_raw_path = set_raw_dir / f"raw_{set_key}.json"
        set_norm_path = set_normalized_dir / "cards.jsonl"

        # Fetch from API (or load cached raw).
        if set_raw_path.exists():
            with open(set_raw_path, "r", encoding="utf-8") as f:
                raw_data = json.load(f)
        else:
            print(f"[fetch] Downloading cards for '{set_key}'...")
            try:
                raw_data = client.fetch_cards_by_set(set_key)
            except Exception as exc:
                print(f"[fetch] Failed to fetch set '{set_key}': {exc}", file=sys.stderr)
                continue
            with open(set_raw_path, "w", encoding="utf-8") as f:
                json.dump(raw_data, f, ensure_ascii=False, indent=2)

        # Normalize.
        if isinstance(raw_data, list):
            cards_raw = [normalize_raw(c, set_key) for c in raw_data]
        elif isinstance(raw_data, dict):
            cards_raw = [normalize_raw(c, set_key) for c in raw_data.values()]
        else:
            print(f"[fetch] Unexpected response shape for '{set_key}'.", file=sys.stderr)
            continue

        # Normalize raw to card and save per-set normalized files.
        norm_cards = [raw_to_card(r) for r in cards_raw]
        
        # Save normalized cards for this set
        if not raw_only:
            with open(set_norm_path, "w", encoding="utf-8") as f:
                for card in norm_cards:
                    f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

        # Track set metadata and save sets_info JSON periodically
        sets_info[set_key] = SetInfo(
            name=set_key.title(),
            key=set_key,
            card_count=len(norm_cards),
        )
        with open(SETS_JSON, "w", encoding="utf-8") as f:
            json.dump({k: asdict(v) for k, v in sets_info.items()}, f, ensure_ascii=False, indent=2)

        sets_data[set_key] = norm_cards
    # Save combined index once after all sets are processed
    if not raw_only:
        with open(CARDS_JSONL, "w", encoding="utf-8") as f:
            for set_key, cards in sets_data.items():
                for card in cards:
                    f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

        total_count = sum(len(cards) for cards in sets_data.values())
        print(f"[fetch] Saved {total_count} cards total to {CARDS_JSONL}")
