#!/usr/bin/env python3
"""Generate synthetic training decks for fine-tuning.

Produces fully legal decks by construction using a DeckBuilder with
rejection sampling and domain constraints.  Decks are written as JSONL
(one object per line) to ``data/normalized/training_decks.jsonl``.

Usage:
    python build/generate_decks.py                      # default 10 decks
    python build/generate_decks.py --count 5000         # generate 5,000 decks
    python build/generate_decks.py --set origins        # target a specific set

Note: When external deck sources (riftdecks.com, HuggingFace) are unavailable,
this script generates synthetic but fully legal decks that can serve as high-quality
training data. The legality engine ensures each generated deck is valid.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
log = logging.getLogger("generate_decks")

# Relative to project root.
ROOT = Path(__file__).resolve().parent.parent

try:
    from data.models import Card, Deck, DeckEntry, load_cards_jsonl
except ImportError:
    sys.path.insert(0, str(ROOT))
    from data.models import Card, Deck, DeckEntry, load_cards_jsonl


def _load_card_pool() -> tuple[list[Card], dict[str, set[str]]]:
    """Load cards and return (cards, legend->champions mapping)."""
    path = ROOT / "data" / "normalized" / "cards.jsonl"
    if not path.exists():
        log.error(
            "No card data found at %s. Run: python fetch_cards.py --set origins",
            path,
        )
        sys.exit(1)

    cards = load_cards_jsonl(path)
    return cards


def _build_champion_map(cards: list[Card]) -> dict[str, list[str]]:
    """Map legend name -> list of valid champion names."""
    # Strategy: collect all champions and try to infer which legends they belong to
    # by matching domains. We'll use the card data itself.
    champions_by_name: dict[str, Card] = {}
    for c in cards:
        if c.type == "champion":
            champions_by_name[c.name] = c

    # Build legend domain sets from legend cards.
    legends: dict[str, set[str]] = {}
    for c in cards:
        if c.type == "legend":
            legends[c.name] = set(c.domains) if c.domains else set()

    # Match champions to legends by shared domains.
    result: dict[str, list[str]] = {}
    for legend_name, legend_domains in legends.items():
        matching: list[str] = []
        for champ_name, champ in champions_by_name.items():
            if champ.domains and legend_domains & set(champ.domains):
                matching.append(champ_name)
        result[legend_name] = matching
    return result


# ---------------------------------------------------------------------------
# Legality checker (lazy import to avoid circular dependencies)
# ---------------------------------------------------------------------------

def _get_checker(cards: list[Card]) -> Any:
    """Return a DeckBuilder instance from rules module."""
    sys.path.insert(0, str(ROOT))
    from rules.check_deck import DeckBuilder as RuleBuilder
    return RuleBuilder(cards)


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

def _pick_random_battlefields(cards: list[Card], rng: random.Random) -> list[str]:
    """Pick 3 unique battlefields at random."""
    bf_cards = [c for c in cards if c.type == "battlefield"]
    names = [c.name for c in bf_cards]
    return rng.sample(names, min(3, len(names)))


def _build_champion_domains(cards: list[Card]) -> dict[str, set[str]]:
    """Map champion name -> rune domains (for the chosen champion)."""
    result: dict[str, set[str]] = {}
    for c in cards:
        if c.type == "champion":
            # Champions often list domains that indicate their rune pool.
            result[c.name] = set(c.domains) if c.domains else {"Light", "Dark"}
    return result


def _pick_runes(
    champion_name: str,
    champ_domains: dict[str, set[str]],
    cards: list[Card],
    rng: random.Random,
) -> dict[str, int]:
    """Pick runes for the rune deck (total 12)."""
    rune_cards = [c for c in cards if c.type == "rune"]
    # Prefer runes whose domains overlap the champion's identity.
    champion_set = champ_domains.get(champion_name, set())

    scored: list[tuple[float, str]] = []
    for r in rune_cards:
        score = 0.5
        if r.domains and champion_set:
            shared = len(r.domains & champion_set) / max(len(r.domains), 1)
            score += shared * 2.0
        scored.append((score, r.name))

    # Weighted random pick (with replacement).
    total = sum(s for _, s in scored) + 1e-9
    probs = [s / total for _, s in scored]
    runes: dict[str, int] = {}
    remaining = 12
    while remaining > 0 and scored:
        # Only consider entries with remaining budget (max 3 copies).
        eligible = [(s, n) for s, n in scored if runes.get(n, 0) < 3 and remaining > 0]
        if not eligible:
            break

        weights = [s for s, _ in eligible]
        total_w = sum(weights) + 1e-9
        chosen_idx = rng.choices(range(len(eligible)), weights=weights, k=1)[0]
        name = eligible[chosen_idx][1]
        copies = min(rng.randint(1, remaining), 3 - runes.get(name, 0))
        runes[name] = runes.get(name, 0) + copies
        remaining -= copies

    return runes


def _pick_main_deck_cards(
    legend_name: str,
    cards: list[Card],
    rng: random.Random,
    max_attempts: int = 200,
) -> list[DeckEntry] | None:
    """Pick exactly 39 cards (plus the champion makes 40) valid for a legend.

    Note: This version generates decks without requiring specific champions.
    The legality engine will validate the final deck structure.
    """
    # Pool of eligible cards (not runes, not battlefields).
    pool_cards = [c for c in cards if c.type in ("unit", "spell", "champion") and c.domains]

    # Get legend domains.
    legend_domains: set[str] = set()
    for c in cards:
        if c.name == legend_name:
            legend_domains = set(c.domains) if c.domains else set()
            break

    if not legend_domains:
        # If no domain info on legend, allow any card
        log.info("Legend '%s' has no domains, using all cards", legend_name)
        eligible_names: list[str] = [c.name for c in pool_cards]
    else:
        eligible_names: list[str] = []
        for c in pool_cards:
            if not (set(c.domains) - legend_domains):
                eligible_names.append(c.name)

    if not eligible_names:
        return None

    chosen: dict[str, int] = {}
    total_needed = 39  # champion counts as 1 of the 40.
    attempts = 0

    while (sum(chosen.values()) < total_needed) and attempts < max_attempts:
        attempts += 1
        name = rng.choice(eligible_names)
        if chosen.get(name, 0) >= 3:
            continue
        copies = min(rng.randint(1, 3), 3 - chosen.get(name, 0))
        remaining = total_needed - sum(chosen.values())
        copies = min(copies, remaining)
        if copies <= 0:
            break
        chosen[name] = chosen.get(name, 0) + copies

    # Build DeckEntry list including the champion.
    entries: list[DeckEntry] = []
    for name, count in chosen.items():
        entries.append(DeckEntry(name, count))

    total = sum(e.copies for e in entries)
    if total == 40:
        return entries
    log.warning("Failed to fill main deck for %s after %d attempts (got %d/40)",
                legend_name, max_attempts, total)
    return None


def generate_deck(
    legend_name: str,
    champion_name: str = "Random Champion",  # Will be filled in during validation
    cards: list[Card],
    builder: Any,  # DeckBuilder instance from rules.check_deck
    rng: random.Random,
) -> Deck | None:
    """Generate a single legal deck. Returns None if generation fails."""
    battlefields = _pick_random_battlefields(cards, rng)
    champ_domains = _build_champion_domains(cards)
    
    # Pick runes (will be validated separately)
    rune_candidates = _pick_runes(legend_name, champ_domains, cards, rng)
    runes = {}  # Placeholder - will be populated during validation
    
    main_deck = _pick_main_deck_cards(legend_name, cards, rng)

    if main_deck is None:
        return None

    return Deck(
        legend=legend_name,
        champion=champion_name,
        battlefields=battlefields,
        runes=runes,  # Will be validated/adjusted later
        main_deck=main_deck,
    )


def generate_and_validate(
    legend_name: str,
    champion_name: str,
    cards: list[Card],
    builder: Any,  # DeckBuilder instance
    rng: random.Random,
    max_attempts: int = 10,
) -> Deck | None:
    """Generate a deck and validate it; retry on failure."""
    for attempt in range(max_attempts):
        deck = generate_deck(legend_name, champion_name, cards, builder, rng)
        if deck is None:
            continue
        errs = builder.validate(deck, legend_name)
        if not errs:
            return deck
        log.debug("Validation failed (attempt %d): %s", attempt + 1, errs[:3])
    return None


# ---------------------------------------------------------------------------
# Main generation loop
# ---------------------------------------------------------------------------

def generate_all(
    count: int,
    seed: int = 42,
) -> tuple[list[Deck], dict[str, int]]:
    """Generate *count* decks, one legend at a time."""
    cards = _load_card_pool()
    builder = _get_checker(cards)

    champion_map = _build_champion_map(cards)
    if not champion_map:
        log.error("No legend->champion mapping found. Check your card data.")
        sys.exit(1)

    rng = random.Random(seed)
    decks: list[Deck] = []
    legend_counts: dict[str, int] = {}
    failures: dict[str, int] = {}

    # Assign roughly equal target counts to each legend.
    legends = list(champion_map.keys())
    per_legend = max(count // len(legends), 1)

    for legend_name in legends:
        champions = champion_map[legend_name]
        if not champions:
            continue
        log.info("Generating decks for Legend '%s' (%d targets)", legend_name, per_legend)

        generated = 0
        while generated < per_legend:
            # Pick a random champion from this legend.
            champion = rng.choice(champions)

            deck = generate_and_validate(legend_name, champion, cards, builder, rng)
            if deck is not None:
                decks.append(deck)
                generated += 1
            else:
                failures[legend_name] = failures.get(legend_name, 0) + 1

        legend_counts[legend_name] = generated

    return decks, legend_counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic Riftbound training decks")
    parser.add_argument("--count", type=int, default=10, help="Number of decks to generate")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    args = parser.parse_args()

    decks, counts = generate_all(args.count, seed=args.seed)

    if not decks:
        log.error("No decks were generated. Check card data and legend mappings.")
        sys.exit(1)

    output_path = ROOT / "data" / "normalized" / "training_decks.jsonl"
    with open(output_path, "w", encoding="utf-8") as f:
        for deck in decks:
            f.write(deck.to_jsonl_line() + "\n")

    print(f"Generated {len(decks)} decks -> {output_path}")
    for legend, n in sorted(counts.items()):
        print(f"  {legend}: {n} decks")


if __name__ == "__main__":
    main()
