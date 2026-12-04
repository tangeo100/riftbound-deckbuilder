"""Tests for the legality engine."""

import pytest

from data.models import Card, Deck, DeckBuilder, DeckEntry


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_cards() -> list[Card]:
    """Create a minimal card pool sufficient for testing."""
    return [
        Card(id="l1", name="Eirik", type="legend", set="origins", domains=["Fire", "Dark"], cost=None, might=None),
        Card(id="ch1", name="Hilda", type="champion", set="origins", domains=["Fire"], cost=4, might=3),
        Card(id="u1", name="Gunnar", type="unit", set="origins", domains=["Fire"], cost=2, might=2),
        Card(id="u2", name="Ironfist", type="unit", set="origins", domains=["Fire", "Earth"], cost=3, might=4),
        Card(id="sp1", name="Flame Bolt", type="spell", set="origins", domains=["Fire"], cost=1, might=None),
        Card(id="u3", name="Nemesis", type="unit", set="origins", domains=["Dark"], cost=5, might=5),
        Card(id="r1", name="Ember Rune", type="rune", set="origins", domains=["Fire"]),
        Card(id="bf1", name="Bifrost Arena", type="battlefield", set="origins", domains=[]),
        Card(id="bf2", name="Muspelheim", type="battlefield", set="origins", domains=[]),
        Card(id="bf3", name="Asgard Hall", type="battlefield", set="origins", domains=[]),
    ]


def _build_valid_deck(cards: list[Card]) -> Deck:
    """Build a known-legal deck for the Eirik legend."""
    return Deck(
        legend="Eirik",
        champion="Hilda",
        battlefields=["Bifrost Arena", "Muspelheim", "Asgard Hall"],
        runes={"Ember Rune": 8, "Iron Rune": 4},
        main_deck=[
            DeckEntry("Hilda", 1),
            DeckEntry("Gunnar", 3),
            DeckEntry("Flame Bolt", 3),
            DeckEntry("Ironfist", 3),
            DeckEntry("Nemesis", 3),
        ],
    )


# ---------------------------------------------------------------------------
# Tests — positive cases
# ---------------------------------------------------------------------------

class TestIsValid:
    def test_is_valid_delegates_to_validate(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        # With no legend registered, only structural rules apply and should pass.
        assert builder.is_valid(deck)


# ---------------------------------------------------------------------------
# Tests — structural violations
# ---------------------------------------------------------------------------

class TestStructuralViolations:
    def test_wrong_battlefield_count(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        deck.battlefields = ["Bifrost Arena", "Muspelheim"]  # only 2
        errs = builder.validate(deck)
        assert any("Battlefield count" in e for e in errs)

    def test_duplicate_battlefields(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        deck.battlefields = ["Bifrost Arena", "Bifrost Arena", "Muspelheim"]
        errs = builder.validate(deck)
        assert any("unique" in e.lower() for e in errs)

    def test_wrong_rune_count(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        deck.runes = {"Ember Rune": 5, "Ignited Rune": 3}  # total 8
        errs = builder.validate(deck)
        assert any("Rune count" in e for e in errs)

    def test_wrong_main_deck_size(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        # Remove a card so total is 37.
        deck.main_deck = [DeckEntry("Hilda", 1), DeckEntry("Gunnar", 3)]
        errs = builder.validate(deck)
        assert any("Main deck" in e for e in errs)

    def test_exceeds_copy_limit(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        deck.main_deck = [DeckEntry("Gunnar", 4)]
        errs = builder.validate(deck)
        assert any("copies, max is 3" in e for e in errs)

    def test_unknown_champion(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        deck.champion = "Nonexistent Champion"
        errs = builder.validate(deck, legend_name="Eirik")
        assert any("not found" in e.lower() for e in errs)

    def test_unknown_legend(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        deck = _build_valid_deck(cards)
        errs = builder.validate(deck, legend_name="Nonexistent Legend")
        assert any("unknown" in e.lower() for e in errs)


# ---------------------------------------------------------------------------
# Tests — legend / champion domain registration
# ---------------------------------------------------------------------------

class TestLegendRegistration:
    def test_champion_not_in_legend(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        builder.register_legend("Eirik", ["Fire", "Dark"], ["Hilda"])
        deck = _build_valid_deck(cards)
        deck.champion = "Nemesis"  # not in Eirik's champion list
        errs = builder.validate(deck, legend_name="Eirik")
        assert any("does not match" in e for e in errs)

    def test_champion_valid(self):
        cards = _make_cards()
        builder = DeckBuilder(cards)
        builder.register_legend("Eirik", ["Fire", "Dark"], ["Hilda"])
        deck = _build_valid_deck(cards)
        deck.champion = "Hilda"
        errs = builder.validate(deck, legend_name="Eirik")
        # Should have no champion-related errors.
        assert not any("does not match" in e for e in errs)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
