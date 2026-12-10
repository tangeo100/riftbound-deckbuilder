#!/bin/bash
# Simple wrapper to fetch Riftbound decklists from riftatlas.com using the web crawler
# Usage: ./fetch_decks.sh [--max-decks N] [--cards cards.csv]

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"

# Default values
MAX_DECKS="${1:-50}"
CARDS_FILE=""

echo "Fetching Riftbound decklists from riftatlas.com..."
echo "  Max decks per run: $MAX_DECKS"
echo "  Output: $SCRIPT_DIR/rifatlas_data/decks.jsonl"
echo ""

# Check if Python fetcher exists
if [ ! -f "$SCRIPT_DIR/build/fetch_decks.py" ]; then
    echo "ERROR: Deck fetcher not found. Run: 'pip install playwright'"
    echo "        Also ensure chromium is installed: playwright install chromium"
    exit 1
fi

# Build arguments for the Python fetcher
ARGS="--max-decks $MAX_DECKS"
if [ -n "$CARDS_FILE" ]; then
    ARGS="$ARGS --cards $CARDS_FILE"
fi

echo "Running the web crawler..."
python3 "$SCRIPT_DIR/build/fetch_decks.py" $ARGS 2>&1 || true

echo ""
OUTPUT_FILE="$SCRIPT_DIR/rifatlas_data/decks.jsonl"
if [ -f "$OUTPUT_FILE" ]; then
    DECK_COUNT=$(wc -l < "$OUTPUT_FILE")
    echo "Done! Check $OUTPUT_FILE for fetched decklists ($DECK_COUNT decks)."
else
    echo "Note: No output file created. Check for errors above."
fi
