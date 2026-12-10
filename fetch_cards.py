#!/usr/bin/env python3
"""Fetch and normalize Riftbound card data from HuggingFace.

Downloads raw CSV from Wysme/riftbound-cards dataset, normalizes card data,
and saves to per-set normalized files and combined index.

Usage:
    python fetch_cards.py                    # load all cards from cache
    python fetch_cards.py --download         # re-download latest from HuggingFace
    python fetch_cards.py --set origins      # filter to Origins set only
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

# Import model classes
from data.models import Card, RawCard


# Configuration
RAW_DIR = Path("data/raw")
NORMALIZED_DIR = Path("data/normalized")
CSV_CARDS = RAW_DIR / "cards.csv"
CSV_ERRATA = RAW_DIR / "card_errata.csv"
SETS_JSON = NORMALIZED_DIR / "sets.json"
CARDS_JSONL = NORMALIZED_DIR / "cards.jsonl"  # Combined index

# Set name mappings (from CSV set_code to our lowercase set_key)
SET_CODE_MAPPING = {
    'ogn': 'origins',      # Origins
    'ogs': 'origins',      # Origins Judge Promo (same set)
    'sfd': 'spiritforged',  # Spiritforged  
    'unl': 'unleashed',     # Unleashed
    'ven': 'vendetta',       # Vendetta
    'rad': 'radiance',       # Radiance
}

TARGET_SETS = ["origins", "spiritforged", "unleashed", "vendetta", "radiance"]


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


def normalize_card(raw: dict[str, str], set_key: str) -> Card:
    """Map CSV row to normalized Card object."""
    id_ = raw.get('card_code', '') or raw.get('id', '')
    name = raw.get('full_name', '') or raw.get('name', '')
    
    # Card types
    type_field = raw.get('card_type', '') or raw.get('type', '')
    type_ = (type_field or '').lower() if type_field else 'unknown'
    
    # Domains: CSV has JSON-like strings with quotes like '"["Fire", "Light"]"'
    dom_str = raw.get('domains', '') or raw.get('domain', '')
    domains = []
    if dom_str and '[' in str(dom_str):
        try:
            dom_cleaned = str(dom_str).strip('"\'')
            domains = json.loads(dom_cleaned) if dom_cleaned else []
        except (json.JSONDecodeError, TypeError):
            pass
    
    # Cost (mana cost)
    cost_str = raw.get('energy', '') or raw.get('cost', '') or '0'
    if cost_str and str(cost_str).strip():
        try:
            cost = int(cost_str)
        except ValueError:
            cost = None
    else:
        cost = None
    
    # Might / Power
    might_field = raw.get('might', '') or raw.get('power', '')
    if might_field and str(might_field).strip():
        try:
            might = int(might_field)
        except ValueError:
            might = None
    else:
        might = None
    
    # Ability text (prioritize errata'd version over original)
    ability_original = raw.get('ability_original', '').strip() or ''
    ability_corrected = raw.get('ability_corrected', '').strip() or ''
    
    # Normalize multi-line text to single line for JSON storage
    def normalize_text(text: str) -> str:
        if text:
            return '\n'.join(text.splitlines()).replace('\n', ' ')
        return ''
    
    ability_original = normalize_text(ability_original)
    ability_corrected = normalize_text(ability_corrected)
    
    # Prioritize corrected version over original
    effect = ability_corrected if ability_corrected else ability_original
    
    return Card(
        id=id_,
        name=name,
        type=type_,
        set=set_key,
        domains=domains,
        cost=cost,
        might=might,
        effect=effect if effect else None,
    )


def download_cards_from_huggingface() -> None:
    """Download cards from HuggingFace repository."""
    
    DATASET_ID = "Wysme/riftbound-cards"
    BASE_URL = f"https://huggingface.co/datasets/{DATASET_ID}/resolve/main/"
    
    files_to_download = ["cards.csv", "card_errata.csv"]
    
    for filename in files_to_download:
        url = f"{BASE_URL}{filename}"
        cache_path = RAW_DIR / filename
        
        if cache_path.exists():
            print(f"[download] Already cached: {cache_path} ({cache_path.stat().st_size} bytes)")
            continue
        
        try:
            import requests
            
            resp = requests.get(url, timeout=30)
            
            if resp.status_code == 200:
                with open(cache_path, 'wb') as f:
                    f.write(resp.content)
                
                print(f"[download] Downloaded {filename}: {len(resp.content)} bytes")
            else:
                print(f"[download] Failed to download {filename}: HTTP {resp.status_code}")
                sys.exit(1)
                
        except ImportError:
            print("[download] Error: requests library not installed. Installing...")
            import subprocess
            subprocess.check_call([sys.executable, "-m", "pip", "install", "requests"])
            
            try:
                resp = requests.get(url, timeout=30)
                
                if resp.status_code == 200:
                    with open(cache_path, 'wb') as f:
                        f.write(resp.content)
                    
                    print(f"[download] Downloaded {filename}: {len(resp.content)} bytes")
                else:
                    print(f"[download] Failed to download {filename}: HTTP {resp.status_code}")
                    sys.exit(1)
                    
            except Exception as e:
                print(f"[download] Error downloading {filename}: {type(e).__name__}: {e}")
                sys.exit(1)
        except Exception as e:
            print(f"[download] Error downloading {filename}: {type(e).__name__}: {e}")
            sys.exit(1)


def fetch_and_normalize(set_keys: list[str] = None, download_first: bool = True) -> dict[str, list[dict]]:
    """Download card data from HuggingFace and normalize to tokenized JSONL format.
    
    Args:
        set_keys: Specific sets to process (or None for all)
        download_first: Whether to download fresh if cache is missing
    
    Returns:
        Dict mapping set_key -> list of normalized card dicts
    """
    # Ensure directories exist
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    NORMALIZED_DIR.mkdir(parents=True, exist_ok=True)
    
    # Download latest data if requested and CSV doesn't exist
    if download_first and not CSV_CARDS.exists():
        print("[fetch] Cards CSV not found. Downloading from HuggingFace...")
        download_cards_from_huggingface()

    # Load all cards from CSV
    print(f"[fetch] Loading cards from {CSV_CARDS}...")
    all_cards = load_cards_from_csv(CSV_CARDS)
    
    if not all_cards:
        raise ValueError("No cards loaded from CSV. Check that the file exists and is valid.")
    
    print(f"[fetch] Loaded {len(all_cards)} cards total")

    # Filter to requested sets (or use all if none specified)
    if set_keys is None:
        set_keys = TARGET_SETS
    
    sets_data: dict[str, list[dict]] = {}
    sets_info: dict[str, dict] = {}

    # Group cards by set
    cards_by_set: dict[str, list[dict]] = defaultdict(list)
    
    for card in all_cards:
        set_code = (card.get('set_code') or '').lower()
        mapped_set = SET_CODE_MAPPING.get(set_code, 'unknown')
        
        # Only process known sets
        if mapped_set.lower() not in [k.lower() for k in TARGET_SETS]:
            continue
            
        cards_by_set[mapped_set].append(card)

    # Process each set
    for set_key in set_keys:
        if set_key in SET_CODE_MAPPING.values():
            # Set-specific normalized path
            set_norm_path = NORMALIZED_DIR / set_key / "cards.jsonl"
            
            # Ensure set-specific directory exists
            (NORMALIZED_DIR / set_key).mkdir(parents=True, exist_ok=True)
            
            if set_key in cards_by_set:
                cards_raw_list = cards_by_set[set_key]
                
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
                    
                    # Create normalized card object using model class
                    norm_card = normalize_card(r, set_key)
                    
                    norm_cards.append(norm_card)
                
                # Save normalized cards for this set
                with open(set_norm_path, "w", encoding="utf-8") as f:
                    for card in norm_cards:
                        f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

                # Track set metadata
                sets_info[set_key] = {
                    "name": set_key.title(),
                    "key": set_key,
                    "card_count": len(norm_cards),
                }
                
                sets_data[set_key] = norm_cards
                
                print(f"[fetch] Normalized and saved {len(norm_cards)} cards for {set_key}")

    # Save combined index of all sets once after all sets are processed
    if sets_data:
        with open(CARDS_JSONL, "w", encoding="utf-8") as f:
            for cards in sets_data.values():
                for card in cards:
                    f.write(json.dumps(asdict(card), ensure_ascii=False) + "\n")

        total_count = sum(len(cards) for cards in sets_data.values())
        print(f"[fetch] Saved {total_count} cards total to {CARDS_JSONL}")
        
        # Save set metadata
        with open(SETS_JSON, "w", encoding="utf-8") as f:
            json.dump(sets_info, f, ensure_ascii=False, indent=2)

    return sets_data


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Fetch and normalize Riftbound card data from HuggingFace")
    parser.add_argument("--download", action="store_true", help="Download latest cards from HuggingFace if not cached")
    parser.add_argument("--set", "-s", action="append", dest="sets", help="Specific set to fetch (can be specified multiple times)")
    
    args = parser.parse_args()
    
    # Parse sets argument
    if args.sets:
        set_keys = [s.lower() for s in args.sets]
    else:
        set_keys = None
    
    # Fetch and normalize cards
    fetch_and_normalize(
        set_keys=set_keys,
        download_first=args.download or not CSV_CARDS.exists(),
    )
    
    print("\nDone! Cards are ready to use.")
    return 0


if __name__ == "__main__":
    exit(main())
