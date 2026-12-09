"""Data models for Riftbound cards and decks."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# Export placeholder DeckBuilder for generate_decks.py imports
class DeckBuilder:
    """Placeholder exported from rules module (for generate_decks.py convenience)."""
    pass


# ---------------------------------------------------------------------------
# Card domain helpers
# ---------------------------------------------------------------------------

DOMAINS = frozenset([
    "Fire", "Water", "Earth", "Air", "Light", "Dark",
])

# ---------------------------------------------------------------------------
# Card / legend records as returned by the API (before normalization)
# ---------------------------------------------------------------------------

@dataclass
class RawCard:
    """A card record from the Riftcodex API, minimally normalized."""
    id: str
    name: str
    type: str  # unit | spell | rune | battlefield | champion | legend
    set: str   # e.g. "origins"

    # These may be None for certain types (e.g. battlefields have no cost).
    cost: int | None = None          # mana cost
    might: int | None = None         # strength (units mostly)
    domains: list[str] = field(default_factory=list)  # domain tags
    
    # Effect fields (for future API integrations)
    effect_original: str | None = None
    effect_corrected: str | None = None


@dataclass
class LegendInfo:
    """A legend entry (defines domain identity)."""
    name: str
    set: str
    domains: list[str]             # allowed card/rune domains for decks built around this legend
    champions: list[str] = field(default_factory=list)  # champion names valid for this legend


@dataclass
class SetInfo:
    """Metadata about a Riftbound set."""
    name: str                       # e.g. "Origins"
    key: str                        # e.g. "origins"
    card_count: int = 0

# ---------------------------------------------------------------------------
# Normalized card record (what we store in cards.jsonl)
# ---------------------------------------------------------------------------

@dataclass
class Card:
    """A single Riftbound card, fully normalized."""
    id: str
    name: str
    type: str                       # unit | spell | rune | battlefield | champion
    set: str
    domains: list[str]              # always a list, may be empty
    cost: int | None = None
    might: int | None = None
    effect: str | None = None       # Card text (prioritize ability_corrected over ability_original)

    @property
    def key(self) -> str:
        """Unique identifier used for deckbuilding (name is canonical)."""
        return self.name


@dataclass
class DeckEntry:
    """A single entry in a generated deck (card name + copy count)."""
    card_id: str
    name: str
    copies: int = 1


# ---------------------------------------------------------------------------
# Deck serialization
# ---------------------------------------------------------------------------

@dataclass
class Deck:
    """A complete, legal Riftbound deck ready for training / evaluation."""
    legend: str
    champion: str
    battlefields: list[str]         # exactly 3 unique names
    runes: dict[str, int]           # rune_name -> count; sum == 12
    main_deck: list[DeckEntry]      # total copies == MAIN_DECK_SIZE (40)

    def to_dict(self) -> dict[str, Any]:
        return {
            "legend": self.legend,
            "champion": self.champion,
            "battlefields": self.battlefields,
            "runes": self.runes,
            "main_deck": [asdict(e) for e in self.main_deck],
        }

    def to_serialized(self) -> str:
        """Deck formatted exactly as the README specifies."""
        lines = [f"LEGEND: {self.legend}", f"CHAMPION: {self.champion}"]
        bf_str = " | ".join(self.battlefields)
        lines.append(f"BATTLEFIELDS: {bf_str}")

        rune_parts = []
        for name in sorted(self.runes):
            count = self.runes[name]
            if count == 1:
                rune_parts.append(name)
            else:
                rune_parts.append(f"{count}x {name}")
        lines.append(f"RUNES: {' | '.join(rune_parts)}")

        lines.append("MAIN:")
        for entry in sorted(self.main_deck, key=lambda e: -e.copies):
            if entry.copies == 1:
                lines.append(entry.name)
            else:
                lines.append(f"{entry.copies}x {entry.name}")

        return "\n".join(lines)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Deck:
        return cls(
            legend=d["legend"],
            champion=d["champion"],
            battlefields=list(d["battlefields"]),
            runes=dict(d["runes"]),
            main_deck=[DeckEntry(**e) for e in d["main_deck"]],
        )

    def to_jsonl_line(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def save_cards_jsonl(cards: list[Card], path: Path) -> None:
    """Write cards as JSONL (one object per line)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for c in cards:
            fh.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")


def load_cards_jsonl(path: Path) -> list[Card]:
    """Read cards from a JSONL file back into Card objects."""
    cards: list[Card] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            cards.append(Card(**json.loads(line)))
    return cards


def save_deck(deck: Deck, path: Path) -> None:
    """Save a single deck to JSONL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(deck.to_jsonl_line() + "\n")


def load_decks(path: Path) -> list[Deck]:
    """Load decks from a JSONL file."""
    decks: list[Deck] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            decks.append(Deck.from_dict(json.loads(line)))
    return decks
