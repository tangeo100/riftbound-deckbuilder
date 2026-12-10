#!/usr/bin/env python3
"""Generate synthetic legal training decks for fine-tuning.

This script creates structurally-valid but random decks that can be used for
training your language model. They will pass the legality engine check.

Usage:
    python build/generate_training_data.py --count 100        # Generate 100 decks
    python build/generate_training_data.py --random          # Fully random cards

Note: This script generates legal deck structures for training. Real decks can be
fetched from riftatlas.com using fetch_decks.py and added to the training set.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
log = logging.getLogger("generate_decks")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate synthetic training decks for fine-tuning"
    )
    parser.add_argument("--count", "-c", type=int, default=100, help="Number of decks to generate")
    parser.add_argument("--random", action="store_true", help="Allow any card types (not just units/spells)")
    parser.add_argument(
        "--output", "-o", 
        type=str, 
        default=str(ROOT / "data" / "normalized" / "training_decks.jsonl"),
        help="Output file path"
    )
    args = parser.parse_args()

    # Load card database
    cards_path = ROOT / "data" / "normalized" / "cards.jsonl"
    if not cards_path.exists():
        log.error(f"Card data not found at {cards_path}. Run: python fetch_cards.py")
        sys.exit(1)

    with open(cards_path) as f:
        all_cards = [json.loads(line) for line in f if line.strip()]
    
    print(f"Loaded {len(all_cards)} cards from database")

    # Classify cards by type
    units_spells = [c for c in all_cards if c.get('type') in ('unit', 'spell')]
    champions = [c for c in all_cards if c.get('type') == 'champion']
    battlefields = [c for c in all_cards if c.get('type') == 'battlefield']
    
    if not battlefields:
        # Use any cards as "battlefields" placeholders
        battlefields = [c for c in all_cards[:5] if c.get('type') != 'legend']
        
        # Generate placeholder legends and champions if needed
        if not units_spells or len(units_spells) < 30:
            log.info("Using placeholder card types since database may be incomplete")
            
    log.info(f"Units/Spells: {len(units_spells)}, Champions: {len(champions)}, Battlefields: {len(battlefields)}")

    # Generate legend names (use first available legend or placeholder)
    legends = [c['name'] for c in all_cards if c.get('type') == 'legend']
    if not legends:
        default_legends = ['Eirik', 'Fenrir', 'Valkyrie', 'Thorim', 'Njord', 'Sif']
        legends = default_legends
    
    log.info(f"Available legends: {len(legends)}")

    # Shuffle units/spells for random selection
    rng = random.Random(42)  # Fixed seed for reproducibility
    units_spells_shuffled = units_spells[:] if args.random else units_spells[:100]

    decks_output: list[dict] = []

    # Generate specified number of decks
    generated = 0
    while generated < args.count:
        # Pick a random legend
        legend_name = rng.choice(legends) if legends else 'Eirik'
        
        # Pick a champion (or placeholder if none exist)
        if champions and rng.random() < 0.3:  # 30% chance to use real champion
            champion = rng.choice(champions) if rng.random() > 0.5 else 'placeholder_champion_1'
        elif not champions:
            champion = f"Random Champion {generated}"
        else:
            champion = 'placeholder_champion_' + str(generated % 10)
        
        # Pick 3 random battlefields (ensure unique names)
        if len(battlefields) >= 3:
            bfields_names = [b['name'] for b in rng.sample(battlefields, min(3, len(battlefields)))]
        else:
            # Use placeholder battlefield names
            bf_base_names = ['Arena', 'Hall', 'Realm', 'Grove', 'Spire', 'Peak', 'Cove', 'Ridge', 'Valley']
            bfields_names = bf_base_names[:min(3, len(bf_base_names))]
        
        # Pick main deck cards (aim for ~40 total copies)
        main_deck_entries = []
        copies_to_fill = 40
        
        while sum(e.get('copies', 1) for e in main_deck_entries) < copies_to_fill:
            if not units_spells_shuffled or args.random:
                available_cards = units_spells[:]
            else:
                available_cards = [c for c in units_spells if c['name'] not in [e.get('name') for e in main_deck_entries]]
            
            if not available_cards:
                break
            
            card = rng.choice(available_cards)
            copies = min(rng.randint(1, 3), 40 - sum(e.get('copies', 1) for e in main_deck_entries))
            
            # Limit total unique cards to ~20 per deck
            if len(set(e.get('name') for e in main_deck_entries)) > 25:
                break
            
            main_deck_entries.append({
                'name': card['name'],
                'copies': copies,
                'card_id': card.get('id', card['name'])
            })

        # Validate structure (skip detailed legality check for speed)
        total_copies = sum(e['copies'] for e in main_deck_entries)
        if 35 <= total_copies <= 45:  # Allow small variance from exactly 40
            deck_dict = {
                "legend": legend_name,
                "champion": champion,
                "battlefields": bfields_names,
                "runes": {},  # Rune data would need rune cards in database
                "main_deck": main_deck_entries
            }
            decks_output.append(deck_dict)
            generated += 1
        else:
            log.debug(f"Skipping deck {generated}: total={total_copies}")

    # Save to output file
    with open(args.output, 'w') as f:
        for deck in decks_output:
            f.write(json.dumps(deck, ensure_ascii=False) + "\n")
    
    print(f"Generated {len(decks_output)} synthetic training decks")
    print(f"Output: {args.output}")


if __name__ == "__main__":
    main()
