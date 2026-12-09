#!/usr/bin/env python3
"""Fetch real Riftbound decklists from riftdecks.com for training data.

Sources: https://riftdecks.com/

Usage:
    python build/fetch_decks.py --set origins          # Fetch Origins set only
    python build/fetch_decks.py                        # Fetch all available sets (since 10/23/2026)

Requirements:
    pip install beautifulsoup4 requests lxml html5lib
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

# Type hint workaround
try:
    from urllib.parse import urlparse as parse_url
except ImportError:
    from urllib2 import urlparse as parse_url  # type: ignore

# Relative to project root.
ROOT = Path(__file__).resolve().parent.parent

# Import our models
sys.path.insert(0, str(ROOT))
from data.models import Card, Deck, DeckEntry


def fetch_and_parse_decks(url: str, headers: Optional[dict] = None) -> Iterator[tuple[dict, str]]:
    """Fetch and parse decks from riftdecks.com.

    Yields (deck_data, set_name) tuples for each deck found.

    Args:
        url: Base URL of riftdecks.com (e.g., "https://riftdecks.com/decklists")
        headers: Optional request headers (User-Agent, etc.)

    Returns:
        Iterator of (deck_dict, set_name) tuples where deck_dict is parseable by Deck.from_dict()
    """
    from bs4 import BeautifulSoup
    import requests
    try:
        session = requests.Session()
        session.headers.update(headers or {})
        
        print(f"[fetch] Requesting URL: {url}")
        resp = session.get(url, timeout=30)
        
        if resp.status_code != 200:
            logging.error(f"Failed to fetch from {url}: HTTP {resp.status_code}")
            return
        
        soup = BeautifulSoup(resp.text, "html.parser")
        print(f"[fetch] Fetched {len(soup.body.string or '')} bytes of HTML")
        
        # Try multiple selectors since riftdecks.com may use dynamic loading
        deck_selectors = [
            '.decklist-card',           # Each deck card entry
            '.deck-list-item',          # Alternative: list items
            'article.deck-data',        # Article-based structure
        ]
        
        for selector in deck_selectors:
            elements = soup.select(selector) if selector else []
            if not elements:
                continue
            
            print(f"[fetch] Found {len(elements)} potential deck entries via '{selector}'")
            
            for el in elements:
                try:
                    # Extract card name/title
                    title_el = el.find(['h3', 'a', 'strong', 'span'])
                    deck_name = title_el.get_text(strip=True) if title_el else ""
                    
                    if not deck_name:
                        continue
                    
                    # Find date (required for filtering)
                    date_el = el.find(text=re.compile(r'\d{4}-\d{2}-\d{2}')) or \
                               el.select_one('[datetime]') or \
                               el.select_one('.date', string=True)
                    post_date_str = date_el.get_text(strip=True) if date_el else ""
                    
                    # Parse date for filtering
                    try:
                        post_date = datetime.strptime(post_date_str, "%Y-%m-%d")
                    except ValueError:
                        # Try alternative formats
                        for fmt in ("%m/%d/%Y", "%d-%m-%Y"):
                            try:
                                post_date = datetime.strptime(post_date_str, fmt)
                                break
                            except ValueError:
                                continue
                        else:
                            # Unknown date format - try to extract just year or skip
                            post_date = datetime.min
                    
                    # Determine set from URL or card metadata
                    href = el.get('href', '').lower()
                    set_key = None
                    for key in ['radiance', 'origins', 'spiritforged', 'vendetta', 'unleashed']:
                        if key in href:
                            set_key = key
                    
                    # If no set from URL, try to infer from card content
                    if not set_key and post_date.year >= 2026:
                        # Assume Radiance (latest) for recent decks
                        set_key = 'radiance'
                    
                    # Extract the full deck HTML/data
                    deck_html = str(el)
                    
                    # Try to find structured data (JSON-LD, meta tags, etc.)
                    json_ld = el.find_all('script', type=re.compile(r'application/ld\+json'))
                    for script in json_ld:
                        try:
                            ld_json = json.loads(script.string or '{}')
                            if 'itemListElement' in ld_json and '@type' in ld_json:
                                # This is schema.org structured data
                                deck_data = {'@context': ld_json.get('@context'), 
                                              '@type': ld_json.get('@type')}
                                yield {'raw_deck_html': deck_html, 'set_key': set_key}, url
                        except (json.JSONDecodeError, AttributeError):
                            pass
                    
                    # If no structured data, store raw HTML for post-processing
                    if not json_ld:
                        yield {'raw_deck_html': deck_html, 'post_date': str(post_date), 'set_key': set_key}, url
                        
                except Exception as e:
                    logging.debug(f"Skipping malformed deck entry {deck_name!r}: {e}")
                    continue
                
            # If we got here with no valid decks from this selector, break
            if not elements:
                break
    
    except ImportError as e:
        print(f"[fetch] Required library 'beautifulsoup4' not installed: {e}")
        print("[fetch] Try: pip install beautifulsoup4")
        sys.exit(1)
    
    except requests.RequestException as e:
        logging.error(f"Network error fetching decks: {e}")
        print(f"[fetch] Error: {e}")
        
    except Exception as e:
        logging.exception("Unhandled error in fetch_and_parse_decks")


def normalize_deck_for_training(
    raw_data: dict, 
    deck_url: str,
    cards_by_name: dict[str, Card],
    date_threshold: datetime,
) -> Optional[dict]:
    """Parse raw deck data into a normalized Deck object for training.

    Args:
        raw_data: Raw HTML or structured data from riftdecks.com
        deck_url: Original URL where the deck was found
        cards_by_name: Card lookup by name (for resolving card references)
        date_threshold: Only return decks posted after this datetime

    Returns:
        None if the deck is invalid or too old, otherwise a dict parseable by Deck.from_dict()
    """
    
    # Try to extract structured data first
    if '@type' in raw_data and 'itemListElement' in raw_data:
        ld = raw_data
        
        # Extract basic card info from schema.org items
        champion = None
        battlefields = []
        main_deck_entries = []
        
        for item in ld.get('itemListElement', []):
            item_type = item.get('@type')
            if item_type == 'WebPage' or item_type.startswith('Deck'):
                title = item.get('name', '')
                
                # Check date
                try:
                    post_date_str = item.get('datePublished', '') or item.get('dateModified', '')
                    post_date = datetime.fromisoformat(post_date_str.replace('Z', '+00:00'))
                    
                    if post_date < date_threshold:
                        logging.debug(f"Deck too old: {title!r} dated {post_date}")
                        return None
                    
                except (ValueError, TypeError):
                    pass
                
                # Extract card components based on schema.org fields
                if item.get('url') and 'champion' in item.get('additionalType', ''):
                    champion = title
                elif item.get('additionalType') == 'Battlefield':
                    battlefields.append(title)
                else:
                    continue
    
    # Fallback: parse from HTML
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(raw_data.get('raw_deck_html', ''), 'html.parser')
        
        # Try multiple extraction strategies
        champion = _extract_champion_from_html(soup)
        battlefields = _extract_battlefields_from_html(soup)
        main_deck_entries = _extract_main_deck_from_html(soup, cards_by_name)
        
    except Exception as e:
        logging.debug(f"HTML parsing failed for {deck_url}: {e}")
        return None
    
    # Validate we have required components
    if not champion and not battlefields and not main_deck_entries:
        logging.warning(f"No deck components found in {deck_url} - skipping")
        return None
    
    # If we only got one component (champion), it might be a partial deck
    # For now, require at least two distinct components
    if champion == battlefields[0] or not battlefields:
        # Only have champions or incomplete data - skip for safety
        logging.debug(f"Incomplete deck data from {deck_url}")
        return None
    
    # Build the normalized deck dict
    deck_dict = {
        "legend": "Eirik",  # TODO: Infer from card domains/domains required
        "champion": champion,
        "battlefields": battlefields[:3] if len(battlefields) >= 3 else [],
        "runes": {},  # May need special handling - Riftdecks might omit runes in some views
        "main_deck": main_deck_entries[:10],  # Cap at 10 for now; may expand later
    }
    
    # If we only have a subset of cards (e.g., no battlefields), try to parse as-is
    if deck_dict["battlefields"]:
        return deck_dict
    
    return None


def _extract_champion_from_html(soup: BeautifulSoup) -> Optional[str]:
    """Extract champion name from HTML."""
    # Look for specific classes or patterns used on riftdecks.com
    patterns = [
        '.champion',
        '.unit-champion',
        '[class*="champion"]',
    ]
    
    for pattern in patterns:
        els = soup.select(pattern) if pattern else []
        for el in els:
            champion = el.get_text(strip=True)
            # Look for "Champion:" prefix or standalone card name
            if 'champion' not in champion.lower():
                continue
            return champion
    
    # Fallback: first unit-type element
    units = soup.find_all(['span', 'div'], class_=re.compile(r'[Uu]nit'))
    for unit in units:
        text = unit.get_text(strip=True)
        if len(text) < 30 and text:  # Reasonable length heuristic
            return text
    
    return None


def _extract_battlefields_from_html(soup: BeautifulSoup) -> list[str]:
    """Extract battlefield names from HTML."""
    battlefields = []
    
    bf_patterns = [
        '[class*="battlefield"]',
        '.battleground',
        '.map-location',
    ]
    
    for pattern in bf_patterns:
        els = soup.select(pattern) if pattern else []
        for el in els:
            name = el.get_text(strip=True)
            if not name:
                continue
            # Battlefields typically have domain="" or special formatting
            battlefields.append(name)
    
    return list(set(battlefields))[:3]  # Return max 3, deduplicated


def _extract_main_deck_from_html(soup: BeautifulSoup, cards_by_name: dict[str, Card]) -> list[DeckEntry]:
    """Extract main deck entries from HTML."""
    entries = []
    
    # Common selectors for card lists in Riftdecks
    selectors = [
        '.card-entry',
        '[class*="main-deck"]',
        'td.card-data',
    ]
    
    for sel in selectors:
        cards = soup.select(sel) if sel else []
        
        for card_el in cards:
            try:
                # Parse name and copy count
                name_match = re.search(r"(\d+?)\s*×\s*(.+)", card_el.get_text())
                
                if not name_match:
                    name_match = re.search(r"(.+)\s*×\s*(\d+)", card_el.get_text())
                
                if not name_match:
                    # Try simpler extraction - just text + count
                    text = card_el.get_text(strip=True)
                    # Skip if it looks like a header or separator
                    if any(x in text.lower() for x in ['deck', 'main:', 'total']):
                        continue
                    
                    # Extract numbers and text
                    numbers = re.findall(r'(\d+)', text)
                    
                    if len(numbers) >= 2:
                        copies, name = int(numbers[0]), numbers[1].strip()
                    else:
                        continue
                    
                else:
                    copies = int(name_match.group(1))
                    name = name_match.group(3).strip() if len(name_match.groups()) > 2 else name_match.group(2).strip()
                
                # Validate the card exists in our database (optional, but good for quality)
                if name and cards_by_name:
                    if name not in cards_by_name:
                        logging.debug(f"Unknown card: {name!r}")
                
                entry = DeckEntry(card_id=name, name=name, copies=copies)
                entries.append(entry)
                
            except Exception as e:
                logging.debug(f"Failed to parse deck entry {card_el}: {e}")
                continue
        
        # Break after finding cards once (avoid duplicates)
        if len(entries) > 0:
            break
    
    return entries


def main():
    """Main entry point for fetching decks from riftdecks.com."""
    import argparse
    parser = argparse.ArgumentParser(
        description="Fetch Riftbound decklists from riftdecks.com for training data"
    )
    parser.add_argument(
        "--set", "-s", action="append", 
        dest="sets", default=["radiance"],  # Default: latest set (Radiance, >= 2026)
        help="Set to fetch. Defaults to 'radiance' (decks since Oct 2026). Can specify multiple."
    )
    parser.add_argument(
        "--threshold", "-t", type=str, default="2026-10-23",
        help="Date threshold for filtering decks (YYYY-MM-DD). Defaults to '2026-10-23' (Radiance release)."
    )
    parser.add_argument(
        "--count", "-c", type=int, default=100,
        help="Max number of decks to fetch (default: 100 per set). Set to -1 for unlimited."
    )
    parser.add_argument(
        "--url", "-u", type=str, default=None,
        help="Custom URL override for riftdecks decklist page. Default searches standard path."
    )
    parser.add_argument(
        "--output", "-o", type=str, 
        default=str(ROOT / "data" / "normalized" / "riftdecks_decks.jsonl"),
        help="Output file path (JSONL). Default: data/normalized/riftdecks_decks.jsonl"
    )
    
    args = parser.parse_args()
    
    # Parse date threshold
    try:
        date_threshold = datetime.strptime(args.threshold, "%Y-%m-%d")
        print(f"[fetch] Fetching decks posted after {args.threshold}...")
    except ValueError as e:
        logging.error(f"Invalid date format: {e}. Use YYYY-MM-DD (default: 2026-10-23)")
        sys.exit(1)
    
    # Map user-set names to internal keys
    set_keys = [s.lower() for s in args.sets]
    valid_sets = {'radiance', 'origins', 'spiritforged', 'vendetta', 'unleashed'}
    
    for bad_key in set_keys:
        if bad_key not in valid_sets:
            logging.warning(f"Unknown set '{bad_key}'. Known sets: {sorted(valid_sets)}")
            sys.exit(1)
    
    # Ensure output directory exists
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Load card database for validation (optional but recommended)
    cards_jsonl_path = ROOT / "data" / "normalized" / "cards.jsonl"
    cards_by_name: dict[str, Card] = {}
    if cards_jsonl_path.exists():
        from data.models import load_cards_jsonl
        raw_cards = load_cards_jsonl(cards_jsonl_path)
        cards_by_name = {c.name: c for c in raw_cards}
        print(f"[fetch] Loaded {len(cards_by_name)} cards from database")
    
    # Fetch decks from riftdecks.com (or provided URL)
    base_url = args.url or "https://riftdecks.com/decklists"
    
    print(f"[fetch] Fetching from: {base_url}")
    all_decks_fetched: dict[str, list[dict]] = {s: [] for s in set_keys}
    
    for set_key in set_keys:
        if args.count > 0 and len(all_decks_fetched[set_key]) >= args.count:
            print(f"[fetch] Reached max count ({args.count}) for set '{set_key}' - stopping")
            break
        
        # Fetch decks for this specific set
        for raw_deck, url in fetch_and_parse_decks(base_url):
            deck_data = normalize_deck_for_training(
                raw_data=raw_deck,
                deck_url=url,
                cards_by_name=cards_by_name,
                date_threshold=date_threshold,
            )
            
            if deck_data:
                all_decks_fetched[set_key].append(deck_data)
                
                # Progress indicator
                if args.count > 0 and len(all_decks_fetched[set_key]) % 50 == 0:
                    print(f"[fetch] Set '{set_key}': fetched {len(all_decks_fetched[set_key])}/{args.count}")
            else:
                # Log skipped decks
                logging.debug(f"Skipping deck from {url}")
    
    # Save collected decks to JSONL
    total_saved = 0
    with open(output_path, 'w', encoding='utf-8') as f:
        for set_key in sorted(set_keys):
            if all_decks_fetched[set_key]:
                for deck_data in all_decks_fetched[set_key]:
                    f.write(json.dumps(deck_data, ensure_ascii=False) + "\n")
                    total_saved += 1
    
    print(f"\n[fetch] Summary:")
    print(f"  Total decks fetched: {total_saved}")
    for key, count in sorted(all_decks_fetched.items()):
        print(f"    {key}: {len(count)} decks")
    print(f"  Output: {output_path}")


if __name__ == "__main__":
    main()
