"""Project configuration."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent

# API - Using static CSV data from HuggingFace (Riot Games source)
# NOTE: Direct API calls to riftcodex.com are unavailable/unreliable
# We download cards once from https://huggingface.co/datasets/Wysme/riftbound-cards


# Target scope (v1)
TARGET_SETS = ["origins", "spiritforged", "unleashed", "vendetta", "radiance"]  # candidates: origins, spiritforged
FORMAT_1V1 = True

# Deck construction limits
MAIN_DECK_SIZE = 40
RUNE_DECK_SIZE = 12
BATTLEFIELD_COUNT = 3
MAX_COPIES_PER_CARD = 3
CHAMPION_COUNTS_AS_MAIN_DECK = True

# Data paths
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
NORMALIZED_DIR = DATA_DIR / "normalized"
DECKLIST_DIR = DATA_DIR / "decklists"

# Output files - Combined index for deck building
CARDS_JSONL = NORMALIZED_DIR / "cards.jsonl"
SETS_JSON = NORMALIZED_DIR / "sets.json"
DECK_FORMAT_EXAMPLES = NORMALIZED_DIR / "deck_format_examples.jsonl"


def ensure_dirs() -> None:
    """Create data subdirectories if they don't exist."""
    for d in (RAW_DIR, NORMALIZED_DIR, DECKLIST_DIR):
        d.mkdir(parents=True, exist_ok=True)
