#!/bin/bash
# Simple wrapper to fetch Riftbound decklists from riftdecks.com
# Usage: ./fetch_decks.sh [--since YYYY-MM-DD] [--count N]

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"

# Default values
SINCE_DATE="${1:-2026-10-23}"
COUNT="${2:-100}"
OUTPUT_FILE="$SCRIPT_DIR/data/normalized/riftdecks_decks.jsonl"

echo "Fetching Riftbound decklists from riftdecks.com..."
echo "  Date threshold: $SINCE_DATE"
echo "  Max decks per run: $COUNT"
echo "  Output: $OUTPUT_FILE"
echo ""

# Check if Python fetcher exists
if [ ! -f "$SCRIPT_DIR/build/fetch_decks_from_hf.py" ]; then
    echo "ERROR: Deck fetcher not found. Run:'pip install -r requirements_fetcher.txt'"
    exit 1
fi

# Run the Python fetcher
python3 "$SCRIPT_DIR/build/fetch_decks_from_hf.py" \
    --since "$SINCE_DATE" \
    --output "$OUTPUT_FILE" \
    "$@"

echo ""
echo "Done! Check $OUTPUT_FILE for fetched decklists."
