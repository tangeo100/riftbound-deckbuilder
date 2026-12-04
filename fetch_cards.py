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

def fetch_and_save(set_keys: list[str] | None = None, raw_only: bool = False) -> list[Card]:
    """Fetch card data for the given sets and persist to disk. Returns normalized cards."""
    from config import CARDS_JSONL, RAW_DIR, SETS_JSON
    ensure_dirs()

    client = RiftcodexClient()

    if set_keys is None:
        from config import TARGET_SETS
        set_keys = TARGET_SETS

    all_cards: list[RawCard] = []
    sets_info: dict[str, SetInfo] = {}

    for set_key in set_keys:
        set_path = RAW_DIR / f"raw_{set_key}.json"

        if set_path.exists() and not set_path.stat().st_size:
            print(f"[fetch] Raw file exists but is empty ({set_path}). Refetching.", file=sys.stderr)

        # Fetch from API (or load cached raw).
        if set_path.exists():
            with open(set_path, "r", encoding="utf-8") as f:
                raw_data = json.load(f)
        else:
            print(f"[fetch] Downloading cards for '{set_key}'...")
            try:
                raw_data = client.fetch_cards_by_set(set_key)
            except Exception as exc:
                print(f"[fetch] Failed to fetch set '{set_key}': {exc}", file=sys.stderr)
                continue
            with open(set_path, "w", encoding="utf-8") as f:
                json.dump(raw_data, f, ensure_ascii=False, indent=2)

        # Normalize.
        if isinstance(raw_data, list):
            cards_raw = [normalize_raw(c, set_key) for c in raw_data]
        elif isinstance(raw_data, dict):
            cards_raw = [normalize_raw(c, set_key) for c in raw_data.values()]
        else:
            print(f"[fetch] Unexpected response shape for '{set_key}'.", file=sys.stderr)
            continue

        # Track set metadata.
        sets_info[set_key] = SetInfo(
            name=set_key.title(),
            key=set_key,
            card_count=len(cards_raw),
        )

        all_cards.extend(cards_raw)

    # Save set metadata.
    SETS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(SETS_JSON, "w", encoding="utf-8") as f:
        json.dump({k: asdict(v) for k, v in sets_info.items()}, f, ensure_ascii=False, indent=2)

    # Promote to normalized cards.
    norm_cards = [raw_to_card(r) for r in all_cards]

    if not raw_only:
        save_cards_jsonl(norm_cards, CARDS_JSONL)
        print(f"[fetch] Saved {len(norm_cards)} cards to {CARDS_JSONL}")
    else:
        print(f"[fetch] Raw-only mode — skipped normalization ({len(all_cards)} raw records fetched)")

    return norm_cards


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Riftbound card data from Riftcodex API")
    parser.add_argument("--set", nargs="+", help="Sets to fetch (default: configured TARGET_SETS)")
    parser.add_argument("--raw-only", action="store_true", help="Save raw JSON only, skip normalization")
    args = parser.parse_args()

    set_keys = args.set or None
    cards = fetch_and_save(set_keys, raw_only=args.raw_only)

    if not cards:
        print("No cards were fetched. Check API connectivity.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
