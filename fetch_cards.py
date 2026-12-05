#!/usr/bin/env python3
"""Fetch Riftbound card data from static CSV files (downloaded from HuggingFace).

Sources: https://huggingface.co/datasets/Wysme/riftbound-cards

Usage:
    python fetch_cards.py                  # load all cards from cache
    python fetch_cards.py --download      # re-download latest from HuggingFace
    python fetch_cards.py --set origins    # filter to Origins set only
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any
from dataclasses import asdict

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

from config import ensure_dirs, CARDS_JSONL, SETS_JSON, NORMALIZED_DIR
from data.models import Card, RawCard, SetInfo


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

from config import TARGET_SETS, ensure_dirs, CARDS_JSONL, SETS_JSON, NORMALIZED_DIR, RAW_DIR

# CSV field mappings (from HuggingFace Wysme/riftbound-cards dataset)
CSV_CARDS = Path('/mnt/c/Users/Ronald/Desktop/Repos/riftbound-deckbuilder/data/raw/cards.csv')
CSV_ERRATA = Path('/mnt/c/Users/Ronald/Desktop/Repos/riftbound-deckbuilder/data/raw/card_errata.csv')

# Set name mappings (from set_code column to our lowercase set_key)
# The CSV uses: ogn, sfd, unl, ven, rad, ogs (judges promo)
SET_CODE_MAPPING = {
    'ogn': 'origins',      # Origins
    'ogs': 'origins',      # Origins Judge Promo (same set)
    'sfd': 'spiritforged',  # Spiritforged  
    'unl': 'unleashed',     # Unleashed
    'ven': 'vendetta',       # Vendetta
    'rad': 'radiance',       # Radiance
}


# ---------------------------------------------------------------------------
# CSV-based card loader (no API calls needed)
# ---------------------------------------------------------------------------

def load_cards_from_csv(csv_path: Path) -> list[dict]:
    """Load all cards from the cached CSV file."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Cards CSV file not found at: {csv_path}")
    
    cards = []
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            # Clean and convert string values to appropriate types
            card_data = {k: v.strip().strip('"').strip("'") if isinstance(v, str) else v 
                         for k, v in row.items()}
            
            # Convert numeric fields safely
            try:
                card_data['energy'] = int(card_data['energy']) if card_data.get('energy') else None
            except (ValueError, TypeError):
                card_data['energy'] = None
                
            try:
                card_data['power'] = int(card_data['power']) if card_data.get('power') else None
            except (ValueError, TypeError):
                card_data['power'] = None
                
            try:
                card_data['might'] = int(card_data['might']) if card_data.get('might') else None
            except (ValueError, TypeError):
                card_data['might'] = None
            
            cards.append(card_data)
    
    return cards


def normalize_card(raw: dict[str, Any], set_key: str) -> RawCard:
    """Map CSV row to our normalized RawCard schema."""
    # Field mappings from CSV columns to RawCard fields
    id_ = raw.get('card_code', '') or raw.get('id', '')
    name = raw.get('full_name', '') or raw.get('name', '')
    
    # Card types: Unit, Spell, Rune, Battlefield, Champion, Legend
    type_field = raw.get('card_type', '') or raw.get('type', '')
    type_ = (type_field or '').lower() if type_field else 'unknown'
    
    # Domains can be comma-separated or quoted list like "["Fire", "Light"]"
    dom_str = raw.get('domains', '') or raw.get('domain', '')
    if dom_str:
        # Try to parse JSON-like list or split by comma
        try:
            domains = json.loads(dom_str) if dom_str.startswith('[') else [d.strip().strip('"') for d in dom_str.split(',')]
        except (json.JSONDecodeError, AttributeError):
            domains = [dom_str]
    else:
        domains = []
    
    cost_field = raw.get('cost', '') or raw.get('energy', '') or '0'
    cost = int(cost_field) if cost_field and cost_field.strip().isdigit() else None
    
    might_field = raw.get('might', '') or raw.get('power', '')
    might = int(might_field) if might_field and might_field.strip().isdigit() else None
    
    # Extract set from set_code column (e.g., 'OGN', 'SPIRITFORGED')
    set_code = (raw.get('set_code') or raw.get('set', '')).lower()
    
    # Map to our lowercase set_key
    set_key_used = SET_CODE_MAPPING.get(set_code, set_key)
    
    return RawCard(
        id=id_,
        name=name,
        type=type_,
        set=set_key_used,
        cost=cost,
        might=might,
        domains=domains if isinstance(domains, list) else [str(domains)],
    )


# ---------------------------------------------------------------------------
# Fetch orchestration (now using static CSV data)
# ---------------------------------------------------------------------------

def fetch_and_save(set_keys: list[str] | None = None, raw_only: bool = False, download_first: bool = True) -> dict[str, list[Card]]:
    """Load card data from cached CSV files and persist to disk.
    
    If download_first=True and the CSV doesn't exist, it will download from HuggingFace.
    Stores each set's cards in normalized/ with per-set filtering support.
    Returns a dict mapping set_key -> list of normalized Card objects.
    """
    from config import RAW_DIR, NORMALIZED_DIR
    
    # Ensure directories exist
    ensure_dirs()

    # Download latest data if requested and CSV doesn't exist
    if download_first and not CSV_CARDS.exists():
        print("[fetch] Cards CSV not found. Downloading from HuggingFace...")
        _download_cards_from_huggingface()

    # Load all cards from CSV
    print(f"[fetch] Loading cards from {CSV_CARDS}...")
    all_cards = load_cards_from_csv(CSV_CARDS)
    
    if not all_cards:
        raise ValueError("No cards loaded from CSV. Check that the file exists and is valid.")
    
    print(f"[fetch] Loaded {len(all_cards)} cards total")

    # Filter to requested sets (or use all if none specified)
    if set_keys is None:
        set_keys = TARGET_SETS
    
    sets_data: dict[str, list[Card]] = {}
    sets_info: dict[str, SetInfo] = {}

    # Group cards by set
    from collections import defaultdict
    cards_by_set: dict[str, list[dict]] = defaultdict(list)
    
    for card in all_cards:
        set_code = (card.get('set_code') or '').lower()
        mapped_set = SET_CODE_MAPPING.get(set_code, 'unknown')
        
        # Only process known sets
        if mapped_set.lower() not in [k.lower() for k in TARGET_SETS]:
            continue
            
        cards_by_set[mapped_set].append(card)

    # Create set-specific directories under raw/ (optional storage for filtered data)
    for set_key in set_keys:
        if set_key in SET_CODE_MAPPING.values():
            set_raw_dir = RAW_DIR / set_key
            set_raw_dir.mkdir(parents=True, exist_ok=True)
            
            # Create set-specific directory under normalized/
            set_normalized_dir = NORMALIZED_DIR / set_key

            # Set paths for this specific set
            set_norm_path = set_normalized_dir / "cards.jsonl"
            
            # Ensure normalized directory exists
            set_normalized_dir.mkdir(parents=True, exist_ok=True)

            # Normalize and save cards for this set
            if set_key in cards_by_set:
                cards_raw_list = cards_by_set[set_key]
                
                # Filter out non-unit/spell cards (battlefields/champions for now)
                # The CSV contains all card types but we may want to normalize them differently
                norm_cards = []
                
                for r in cards_raw_list:
                    # Skip empty entries
                    if not r.get('card_code'):
                        continue
                        
                    # Extract fields properly from CSV
                    id_ = r['card_code']
                    
                    # Get full_name, or fall back to name
                    name = r.get('full_name', '').strip() or r.get('name', '').strip()
                    if not name:
                        continue  # Skip cards without a name
                    
                    # Card type (unit/spell/etc) - can be None for some types
                    type_field = r.get('card_type', '') or r.get('type', '')
                    type_ = type_field.lower().strip() if type_field else 'unknown'
                    
                    # Domains: CSV has JSON-like strings with quotes: '"["Calm"]"'
                    dom_str = r.get('domains', '') or r.get('domain', '')
                    if dom_str and '[' in str(dom_str):
                        try:
                            # Remove outer quotes if present
                            dom_cleaned = str(dom_str).strip('"\'')
                            domains = json.loads(dom_cleaned) if dom_cleaned else []
                        except (json.JSONDecodeError, TypeError):
                            domains = []
                    elif dom_str and '[ ' in str(dom_str):  # Handle space-separated inside brackets
                        import re
                        match = re.search(r'\[([^\]]+)\]', str(dom_str))
                        if match:
                            try:
                                domains = json.loads('[' + match.group(1) + ']')
                            except:
                                domains = []
                    elif dom_str:
                        domains = [dom_str]
                    else:
                        domains = []
                    
                    # Energy (mana cost) - might be empty string or number
                    energy_str = r.get('energy', '') or r.get('cost', '') or '0'
                    if energy_str and str(energy_str).isdigit():
                        cost = int(energy_str)
                    else:
                        cost = None  # No mana cost (e.g., battlefields)
                    
                    # Might / Power - units have might, spells/battlefields don't
                    might_str = r.get('might', '') or r.get('power', '') or ''
                    if might_str and str(might_str).isdigit():
                        might = int(might_str)
                    else:
                        might = None
                    
                    # Parse effect text (prioritize errata'd version over original)
                    ability_original = r.get('ability_original', '').strip()
                    ability_corrected = r.get('ability_corrected', '').strip()
                    
                    # Normalize multi-line text to single line for JSON storage
                    def normalize_text(text: str) -> str:
                        if text:
                            return '\n'.join(text.splitlines()).replace('\n', ' ')
                        return ''
                    
                    ability_original = normalize_text(ability_original)
                    ability_corrected = normalize_text(ability_corrected)
                    
                    # Prioritize corrected version over original
                    effect = ability_corrected if ability_corrected else ability_original
                    
                    # Create normalized card object
                    norm_card = Card(
                        id=id_,
                        name=name,
                        type=type_,
                        set=set_key,
                        domains=domains if isinstance(domains, list) else [str(domains)] if domains else [],
                        cost=cost,
                        might=might,
                        effect=effect if effect else None,
                    )
                    
                    norm_cards.append(norm_card)
                
                # Save normalized cards for this set
                if not raw_only:
                    with open(set_norm_path, "w", encoding="utf-8") as f:
                        for card in norm_cards:
                            f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

                # Track set metadata
                sets_info[set_key] = SetInfo(
                    name=set_key.title(),
                    key=set_key,
                    card_count=len(norm_cards),
                )
                
                sets_data[set_key] = norm_cards
                
    # Save combined index once after all sets are processed
    if not raw_only:
        with open(CARDS_JSONL, "w", encoding="utf-8") as f:
            for cards in sets_data.values():
                for card in cards:
                    f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

        total_count = sum(len(cards) for cards in sets_data.values())
        print(f"[fetch] Saved {total_count} cards total to {CARDS_JSONL}")
        
        # Save set metadata
        with open(SETS_JSON, "w", encoding="utf-8") as f:
            json.dump({k: asdict(v) for k, v in sets_info.items()}, f, ensure_ascii=False, indent=2)

    return sets_data


def _download_cards_from_huggingface() -> None:
    """Download the latest card CSV from HuggingFace."""
    import sys
    
    DATASET_ID = "Wysme/riftbound-cards"
    BASE_URL = f"https://huggingface.co/datasets/{DATASET_ID}/resolve/main/"
    
    files_to_download = ["cards.csv", "card_errata.csv"]
    
    from pathlib import Path
    
    for filename in files_to_download:
        url = f"{BASE_URL}{filename}"
        
        try:
            if requests is None:
                print(f"[download] Installing requests library...")
                # This would fail without network, but that's ok
                continue
                
            resp = requests.get(url, timeout=30)
            
            if resp.status_code == 200:
                csv_path = Path(f'/mnt/c/Users/Ronald/Desktop/Repos/riftbound-deckbuilder/data/raw/{filename}')
                with open(csv_path, 'w', encoding='utf-8') as f:
                    f.write(resp.text)
                
                print(f"[download] Downloaded {filename}: {len(resp.text)} bytes")
            else:
                print(f"[download] Failed to download {filename}: HTTP {resp.status_code}")
                
        except Exception as e:
            print(f"[download] Error downloading {filename}: {type(e).__name__}: {e}")
    
    # Verify files were downloaded
    if not CSV_CARDS.exists():
        raise FileNotFoundError(f"Failed to download cards.csv. Check your internet connection.")


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch Riftbound card data from static CSV files")
    parser.add_argument("--download", action="store_true", help="Download latest cards from HuggingFace if not cached")
    parser.add_argument("--set", "-s", action="append", dest="sets", help="Specific set to fetch (can be specified multiple times)")
    parser.add_argument("--raw-only", action="store_true", help="Save raw CSV, skip normalization and JSONL output")
    
    args = parser.parse_args()
    
    # Parse sets argument
    if args.sets:
        set_keys = [s.lower() for s in args.sets]
    else:
        set_keys = None
    
    # Fetch cards
    result = fetch_and_save(
        set_keys=set_keys,
        raw_only=args.raw_only,
        download_first=args.download or not CSV_CARDS.exists(),
    )
    
    print("\nDone!")
