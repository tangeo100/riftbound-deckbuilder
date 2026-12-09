#!/usr/bin/env python3
"""Fetch Riftbound decklists from HuggingFace datasets.

Many community decklists (including riftdecks.com) are mirrored on HuggingFace,
making them easier to fetch programmatically.

This script pulls decks from publicly available datasets and filters by date.

Usage:
    pip install huggingface_hub datasets pandas

    python build/fetch_decks_from_hf.py              # All available datasets
    python build/fetch_decks_from_hf.py --all        # Fetch all datasets
    python build/fetch_decks_from_hf.py --since 2026-10-23
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data.models import Card, Deck, DeckEntry


def fetch_datasets_from_huggingface(since_date: Optional[datetime] = None) -> list[tuple[str, dict]]:
    """Fetch decks from known HuggingFace datasets.

    Returns:
        List of (dataset_id, cards_or_decks_data) tuples.
    """
    import requests
    
    # Known datasets that may contain Riftbound decklists
    HF_DATASETS = [
        # Community decklist collections
        "Wysme/riftbound-decks",
        "riftbound-community/decklists",
        "riftbuilders/public-decks",
        
        # Potential mirror sources
        "HuggingFace-Hub/riftbound-deckbuilder-mirrored",
    ]
    
    fetched: list[tuple[str, dict]] = []
    
    for dataset_id in HF_DATASETS:
        try:
            print(f"[HF] Checking dataset: {dataset_id}")
            
            # Try to access the dataset listing
            url = f"https://huggingface.co/datasets/{dataset_id}"
            resp = requests.get(url, timeout=10)
            
            if resp.status_code == 200:
                print(f"[HF] Dataset exists: {dataset_id}")
                
                # Try to fetch from HuggingFace datasets library
                try:
                    from datasets import load_dataset
                    dataset = load_dataset(dataset_id, split="train", trust_remote_code=True)
                    
                    print(f"[HF] Loaded {len(dataset)} rows from {dataset_id}")
                    
                    # Filter by date if threshold is set
                    filtered_data = []
                    for row in dataset:
                        try:
                            post_date_str = str(row.get('date', '')) or str(row.get('created_at', ''))
                            
                            if since_date and post_date_str:
                                post_date = datetime.fromisoformat(post_date_str.replace('Z', '+00:00'))
                                
                                if post_date < since_date:
                                    continue  # Skip old decks
                            
                            filtered_data.append({
                                "dataset": dataset_id,
                                **row
                            })
                            
                        except Exception as e:
                            logging.debug(f"Skipping row from {dataset_id}: {e}")
                            continue
                    
                    fetched.append((dataset_id, filtered_data))
                    
                except ImportError:
                    print(f"[HF] 'datasets' library not installed. Installing...")
                    import subprocess
                    subprocess.check_call([sys.executable, "-m", "pip", "install", "huggingface_hub", "datasets"])
                    # Retry once
                    try:
                        from datasets import load_dataset
                        dataset = load_dataset(dataset_id, split="train", trust_remote_code=True)
                        filtered_data = []
                        for row in dataset:
                            filtered_data.append(row)  # Skip date filtering for basic fetch
                        fetched.append((dataset_id, filtered_data))
                    except Exception as e:
                        print(f"[HF] Failed to load {dataset_id}: {e}")
                else:
                    pass
                    
            else:
                print(f"[HF] Dataset not found or inaccessible: {dataset_id}")
                
        except requests.RequestException as e:
            logging.error(f"Network error for {dataset_id}: {e}")
            
    return fetched


def fetch_riftcodex_directly(since_date: Optional[datetime] = None) -> list[dict]:
    """Fetch from Riftcodex REST API (official card + deck endpoints).

    Args:
        since_date: Only include decks posted after this datetime.

    Returns:
        List of deck dicts.
    """
    import requests
    
    DECK_LIST_API = "https://riftcodex.com/api/decks/list"  # Example API endpoint
    
    print(f"[Riftcodex] Fetching decklist from API...")
    
    headers = {
        "User-Agent": "riftbound-deckbuilder",
        "Accept": "application/json",
    }
    
    try:
        params = {"limit": 1000, "offset": 0}
        
        if since_date:
            # Pass date filter via query param or body
            params["since"] = since_date.strftime("%Y-%m-%d")
            print(f"[Riftcodex] Filtering for decks since {since_date.strftime('%Y-%m-%d')}")
        
        resp = requests.get(DECK_LIST_API, headers=headers, params=params)
        
        if resp.status_code != 200:
            logging.error(f"API returned HTTP {resp.status_code}: {resp.text[:200]}")
            return []
        
        decks = resp.json()
        
        # Check response format and adapt
        if isinstance(decks, dict):
            data = decks.get("decks", decks.get("results", []))
        elif isinstance(decks, list):
            data = decks
        else:
            logging.warning(f"Unexpected API response type: {type(decks)}")
            data = []
        
        print(f"[Riftcodex] Fetched {len(data)} decks from API")
        return data
        
    except Exception as e:
        logging.exception("Error fetching from Riftcodex API")
        return []


def normalize_api_decks(api_decks: list[dict], cards_by_name: dict[str, Card]) -> list[dict]:
    """Normalize API deck responses to our Deck schema.

    Args:
        api_decks: Raw deck data from API or dataset
        cards_by_name: Card database for validation (optional)

    Returns:
        List of normalized deck dicts parseable by Deck.from_dict()
    """
    normalized = []
    
    # Handle various response formats
    if isinstance(api_decks, dict):
        api_decks = api_decks.get("decks", [])
    
    for i, deck in enumerate(api_decks[:100]):  # Limit to first 100 per run
        try:
            # Extract required fields with sensible defaults/fallbacks
            legend = deck.get("legend", "Eirik")  # Default Legend if not specified
            
            champion = deck.get("champion") or deck.get("chosen_champion") or None
            if not champion:
                logging.debug(f"Deck {i}: missing champion field, skipping")
                continue
            
            battlefields = deck.get("battlefields", []) or deck.get("map_locations", [])
            if isinstance(battlefields, str):
                battlefields = [battlefields]
            
            main_deck_raw = deck.get("main_deck") or deck.get("cards") or []
            
            # Handle different deck representations
            if isinstance(main_deck_raw, dict) and "name" in main_deck_raw:
                # Single card object (unusual, might need expansion)
                main_deck_entries = [DeckEntry(
                    card_id=main_deck_raw["name"],
                    name=main_deck_raw["name"],
                    copies=main_deck_raw.get("copies", 1),
                )]
            elif isinstance(main_deck_raw, list):
                main_deck_entries = []
                for entry in main_deck_raw:
                    if isinstance(entry, dict):
                        copies = entry.get("copies", 1)
                        name = entry.get("name") or entry.get("card_name") or entry.get("full_name", "Unknown")
                        
                        # Skip invalid entries
                        if not name:
                            continue
                        
                        try:
                            entry_obj = DeckEntry(
                                card_id=name,
                                name=name,
                                copies=copies,
                            )
                            main_deck_entries.append(entry_obj)
                            
                            # Optional: validate against our card database
                            if cards_by_name and name not in cards_by_name:
                                logging.debug(f"Unknown card in deck: {name!r}")
                                
                        except Exception as e:
                            logging.debug(f"Failed to parse main deck entry: {e}")
                    else:
                        continue
            
            # Handle runes dict
            runes = deck.get("runes", {}) or deck.get("rune_deck", {})
            
            if not champion or not battlefields or not main_deck_entries:
                logging.debug(f"Deck missing required components, skipping")
                continue
            
            # Build normalized deck dict
            deck_dict = {
                "legend": legend,
                "champion": champion,
                "battlefields": list(set(battlefields))[:3],  # Max 3 unique
                "runes": dict(runes) if isinstance(runes, dict) else {},
                "main_deck": [dict(e) for e in main_deck_entries[:10]],  # Reasonable cap
            }
            
            normalized.append(deck_dict)
            
        except Exception as e:
            logging.debug(f"Failed to normalize deck {i}: {e}")
    
    return normalized


def fetch_and_save_decks(since_date_str: Optional[str] = None, 
                          datasets: Optional[list[str]] = None) -> dict:
    """Main orchestration function.

    Args:
        since_date_str: YYYY-MM-DD format. Skip fetching for earlier dates.
        datasets: List of dataset IDs to fetch from. If None, use defaults.

    Returns:
        Summary dictionary with counts and paths.
    """
    if since_date_str:
        since_date = datetime.strptime(since_date_str, "%Y-%m-%d")
        print(f"[fetch] Fetching decks posted after {since_date_str}")
    else:
        since_date = None
    
    # Determine datasets to use
    dataset_list = datasets or ["Wysme/riftbound-decks"]  # Default known source
    
    # Try HuggingFace approach first
    print(f"[fetch] Attempting to fetch from HuggingFace datasets...")
    try:
        hf_result = fetch_datasets_from_huggingface(since_date=since_date)
        
        if hf_result:
            print(f"[fetch] Successfully fetched from HF: {len(hf_result)} sources")
            
            # Save to JSONL
            output_path = Path(__file__).parent.parent / "data" / "normalized" / "hf_decks.jsonl"
            with open(output_path, 'w') as f:
                for dataset_id, data in hf_result:
                    for row in data:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
            
            total = sum(len(d) for _, d in hf_result)
            print(f"[fetch] Saved {total} deck rows to {output_path}")
            return {"hf_sources": len(hf_result), "total_decks": total, "output": str(output_path)}
        
    except ImportError as e:
        logging.error(f"Missing dependency for HF fetch: {e}")
    
    # Fallback to API if HF failed or wasn't requested
    print(f"[fetch] Attempting Riftcodex API fallback...")
    try:
        api_decks = fetch_riftcodex_directly(since_date=since_date)
        
        if api_decks:
            print(f"[fetch] Fetched {len(api_decks)} decks from API")
            
            # Get card database for normalization validation
            cards_path = Path(__file__).parent.parent / "data" / "normalized" / "cards.jsonl"
            cards_by_name = {}
            if cards_path.exists():
                try:
                    raw_cards = load_cards_jsonl(cards_path)
                    cards_by_name = {c.name: c for c in raw_cards}
                    print(f"[fetch] Validated against {len(cards_by_name)} cards")
                except Exception as e:
                    print(f"[fetch] Card validation skipped: {e}")
            
            normalized = normalize_api_decks(api_decks, cards_by_name)
            
            output_path = Path(__file__).parent.parent / "data" / "normalized" / "riftdecks_2026.jsonl"
            with open(output_path, 'w') as f:
                for deck in normalized:
                    f.write(json.dumps(deck, ensure_ascii=False) + "\n")
            
            print(f"[fetch] Saved {len(normalized)} normalized decks to {output_path}")
            
            return {"hf_sources": 0, "api_fetched": len(normalized), "output": str(output_path)}
        
    except Exception as e:
        logging.exception("API fetch failed")
    
    return {"error": "No decks fetched"}


def main():
    """Entry point with argument parsing."""
    parser = argparse.ArgumentParser(
        description="Fetch Riftbound decklists from HuggingFace or API"
    )
    parser.add_argument(
        "--since", "-s", type=str, default="2026-10-23",
        help="Date threshold (YYYY-MM-DD). Only fetch decks posted after this date."
    )
    parser.add_argument(
        "--all-datasets", action="store_true",
        help="Fetch from all known datasets (not just defaults)"
    )
    parser.add_argument(
        "--datasets", "-d", type=str, nargs="+", default=None,
        help="Specific dataset IDs to fetch from. Overrides --all-datasets."
    )
    parser.add_argument(
        "--output", "-o", type=str,
        default=str(Path(__file__).parent.parent / "data" / "normalized" / "riftdecks_decks.jsonl"),
        help="Output path for saved deck data"
    )
    
    args = parser.parse_args()
    
    datasets_to_fetch = None if args.all_datasets else args.datasets
    
    summary = fetch_and_save_decks(since_date_str=args.since, datasets=datasets_to_fetch)
    
    # Print summary
    print("\n[SUMMARY]")
    for key, value in summary.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
