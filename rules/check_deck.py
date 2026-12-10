"""Legality engine for Riftbound deck construction.

Provides a single entry-point ``check_deck`` that validates a complete deck
against tournament rules and returns human-readable error/warning messages.

Also provides a ``is_legal`` convenience wrapper that delegates to
DeckBuilder.is_valid().
"""

from __future__ import annotations

import json
from data.models import Card, Deck, DeckEntry


def _load_banned_cards() -> dict[str, str]:
    """Load banned cards from config file.
    
    Returns a mapping of banned card names to their ban reason/version.
    Uses rules/banned_cards.json or falls back to empty dict if not found.
    """
    try:
        import os
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        bans_path = os.path.join(base_dir, "rules", "banned_cards.json")
        
        if os.path.exists(bans_path):
            with open(bans_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {
                    name.lower().strip(): info.get("reason", "Banned") 
                    for name, info in data.get("banned_cards", {}).items()
                }
    except Exception:
        pass
    
    return {}


# Load banned cards at module import time
_BANNED_CARDS = _load_banned_cards()


class DeckBuilder:
    """Stateful builder for constructing and validating decks."""

    def __init__(self, cards: list[Card]):
        self.cards = {c.name: c for c in cards}
        self._legend_domains: dict[str, set[str]] = {}
        self._champion_domains: dict[str, set[str]] = {}
        self._legend_champions: dict[str, set[str]] = {}

    @staticmethod
    def _flatten_deck_entries(entries: list[dict]) -> list[tuple[str, int]]:
        """Flatten deck entries to (name, copies) pairs."""
        return [(e.get("name", ""), e.get("copies", 0)) for e in entries]

    @staticmethod
    def _flatten_rune_entries(runes: dict[str, int]) -> list[tuple[str, int]]:
        """Flatten rune dictionary to (name, count) pairs."""
        return [(name, count) for name, count in runes.items()]

    def register_legend(self, legend_name: str, domains: list[str], champions: list[str]) -> None:
        """Register which domains and champions are allowed for a legend."""
        self._legend_domains[legend_name] = set(domains)
        self._legend_champions[legend_name] = set(champions)

    def register_champion_domains(self, champion_name: str, domains: list[str]) -> None:
        """Register the rune-domain identity for a chosen champion."""
        self._champion_domains[champion_name] = set(domains)

    # ------------------------------------------------------------------
    # Deck-level validation
    # ------------------------------------------------------------------

    def validate(
        self,
        deck: Deck,
        legend_name: str | None = None,
    ) -> list[str]:
        """Return a list of error messages (empty if the deck is legal).

        Parameters are supplied explicitly for flexibility in testing;
        if *deck* already carries all data they are also read from ``deck``.
        """
        legend_name = legend_name or deck.legend
        errors: list[str] = []

        # 6. Check for banned cards first (before any other checks).
        banlist = _BANNED_CARDS
        all_deck_cards = list(self._flatten_deck_entries(deck.main_deck)) + \
                         list(self._flatten_rune_entries(deck.runes))
        for card_name, _ in all_deck_cards:
            if card_name and card_name.lower() in banlist:
                reason = banlist[card_name.lower()]
                errors.append(
                    f"'{card_name}' is banned ({reason}). Remove from deck."
                )

        # 1. Legend must exist and be known.
        if not self._legend_domains.get(legend_name):
            if legend_name not in (c for c in self.cards if self.cards[c].type == "legend"):
                errors.append(f"Legend '{legend_name}' is unknown or has no domain data.")
                return errors

        # 6. Check for banned cards in main deck and runes.
        banlist = _BANNED_CARDS
        all_deck_cards = list(self._flatten_deck_entries(deck.main_deck)) + \
                         list(self._flatten_rune_entries(deck.runes))
        for card_name, _ in all_deck_cards:
            if card_name and card_name.lower() in banlist:
                reason = banlist[card_name.lower()]
                errors.append(
                    f"'{card_name}' is banned ({reason}). Remove from deck."
                )

        # 1. Legend must exist and be known.
        champion = self.cards.get(deck.champion)
        if not champion:
            errors.append(f"Champion '{deck.champion}' not found in card pool.")
        elif champion.type not in ("champion", "unit"):
            errors.append(f"'{deck.champion}' is not a valid champion (type={champion.type}).")
        else:
            allowed = self._legend_champions.get(legend_name)
            if allowed and deck.champion not in allowed:
                errors.append(
                    f"Champion '{deck.champion}' does not match Legend "
                    f"'{legend_name}' domain identity."
                )

        # 2. Chosen Champion must exist and match the Legend's allowed list.
        if len(deck.battlefields) != 3:
            errors.append(
                f"Battlefield count is {len(deck.battlefields)}, expected 3."
            )
        elif len(set(deck.battlefields)) < 3:
            errors.append("Battlefields must have unique names.")

        # 3. Battlefields (exactly 3, unique names).
        total_runes = sum(deck.runes.values())
        if total_runes != 12:
            errors.append(
                f"Rune count is {total_runes}, expected 12."
            )
        champ_domains = self._champion_domains.get(deck.champion)
        if champ_domains and deck.runes:
            valid_domains = set()
            for card_name in deck.runes:
                card = self.cards.get(card_name)
                if card:
                    valid_domains.update(card.domains)
            # If we can't resolve domains, skip this check.
            if champ_domains and valid_domains:
                invalid = set(deck.runes.keys()) - valid_domains
                if invalid:
                    errors.append(
                        f"Runes must match Champion '{deck.champion}' domains. "
                        f"Invalid rune names: {sorted(invalid)}."
                    )

        # 4. Runes (total == 12, domains valid for chosen champion).
        total_main = sum(e.copies for e in deck.main_deck)
        if total_main != 40:
            errors.append(
                f"Main deck has {total_main} cards (counting copies), expected 40."
            )

        # 5. Main deck structure.
        for entry in deck.main_deck:
            if entry.copies > 3:
                errors.append(f"'{entry.name}' has {entry.copies} copies, max is 3.")

        # Duplicate entries across the main deck (same card_id).
        seen_names: set[str] = set()
        for entry in deck.main_deck:
            if entry.name in seen_names:
                errors.append(f"'{entry.name}' appears as a separate entry; merge with existing copies.")
            seen_names.add(entry.name)

        # 6. Domain legality for every card.
        legend_domains = self._legend_domains.get(legend_name, set())
        if legend_domains:
            for entry in deck.main_deck:
                card = self.cards.get(entry.name)
                if card and card.domains:
                    allowed = card.domains & legend_domains
                    if not allowed:
                        errors.append(
                            f"'{entry.name}' domains {card.domains} do not match "
                            f"Legend '{legend_name}' domains {legend_domains}."
                        )

        return errors

    def is_valid(self, deck: Deck, legend_name: str | None = None) -> bool:
        """Return True if the deck passes all legality checks."""
        return len(self.validate(deck, legend_name)) == 0


# ---------------------------------------------------------------------------
# Convenience / backward-compat
# ---------------------------------------------------------------------------

def check_deck(
    deck_dict: dict,
    cards_by_name: dict[str, Card] | None = None,
    legend_name: str | None = None,
) -> list[str]:
    """Validate a parsed deck and return error messages.

    This is the legacy top-level function signature kept for compatibility.
    New code should prefer ``DeckBuilder.validate``.
    """
    deck = Deck.from_dict(deck_dict)
    builder = DeckBuilder(list(cards_by_name.values())) if cards_by_name else DeckBuilder([])
    return builder.validate(deck, legend_name)
