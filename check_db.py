import json
from pathlib import Path

# Check the card database to see what legends exist
cards_path = Path("/mnt/c/Users/Ronald/Desktop/Repos/riftbound-deckbuilder/data/normalized/cards.jsonl")

with open(cards_path) as f:
    cards = [json.loads(line) for line in f if line.strip()]

# Find all legend-type cards
legends = [c for c in cards if c.get('type') == 'legend']

print(f"Found {len(legends)} legends:")
for leg in sorted(legends, key=lambda x: x['name']):
    print(f"  - {leg['name']} (domains: {leg.get('domains', [])})")

# Check champions
champions = [c for c in cards if c.get('type') == 'champion']
print(f"\nFound {len(champions)} champions:")
for champ in sorted(champions, key=lambda x: x['name'])[:20]:  # Show first 20
    print(f"  - {champ['name']} (domains: {champ.get('domains', [])})")

# Check what domains we have
all_types = set(c.get('type', '') for c in cards)
print(f"\nAll card types in database: {sorted(all_types)}")
