# Fetching Real Training Decks from riftdecks.com

This repository includes scripts to collect real Riftbound decklists for training your language model. The fetched decks are saved in JSONL format, compatible with the existing training pipeline.

## Quick Start

### Install dependencies

```bash
pip install -r requirements_fetcher.txt
```

### Fetch decks posted after 2026-10-23 (Radiance release)

```bash
# One-liner using the main fetcher script
python build/fetch_decks_from_hf.py --since 2026-10-23

# Or using the HTML scraper directly (if riftdecks.com is accessible)
pip install beautifulsoup4 requests lxml
python build/fetch_decks.py --since 2026-10-23 --count 100
```

### Output

Decks are saved to: `data/normalized/riftdecks_decks.jsonl`

This file is ready to be used with the training pipeline or for validation tests.

## How It Works

The fetcher tries multiple sources in order:

1. **HuggingFace datasets** - Community decks from repositories like `Wysme/riftbound-decks`
2. **riftdecks.com API** (if available)
3. **riftdecks.com HTML scraping** (fallback, requires network access)

All fetched decks are filtered by:
- Publication date (must be after the threshold)
- Card set validation (ensures compatibility with your card database)
- Structural validation (complete deck components)

## Available Fetcher Scripts

### `build/fetch_decks_from_hf.py`
Fetches from HuggingFace datasets and APIs. Preferred method when network access to riftdecks.com is restricted.

**Usage:**
```bash
python build/fetch_decks_from_hf.py \
    --since 2026-10-23 \
    --all \           # Fetch from all known datasets
    -o custom_output.jsonl  # Optional: specify output path
```

### `build/fetch_decks.py`
Direct HTML scraper for riftdecks.com. Use this if you have direct network access to the website.

**Usage:**
```bash
python build/fetch_decks.py \
    --set radiance \   # Target set (origins, spiritforged, etc.)
    --since 2026-10-23 \
    --count 100       # Max decks per run (set -1 for unlimited)
```

## Combining Fetched and Generated Decks

After fetching real decks, you can combine them with synthetically generated ones:

```bash
# Generate synthetic legal decks
python build/generate_decks.py --count 5000

# Fetch real decks
python build/fetch_decks_from_hf.py --since 2026-10-23

# Combined training file (if you want both):
cat \
    data/normalized/riftdecks_decks.jsonl \
    data/normalized/training_decks.jsonl \
    > data/normalized/all_training_data.jsonl
```

## Notes on Date Filtering

The `--since` parameter filters decks by publication date. For datasets without explicit dates, all rows are included but you may need to post-process them:

```bash
# Post-filter for recent decks only
python3 << 'EOF'
import json
from pathlib import Path

with open('data/normalized/riftdecks_decks.jsonl') as f:
    with open('filtered_recent_decks.jsonl', 'w') as out:
        count = 0
        for line in f:
            deck = json.loads(line)
            # Your custom date logic here if needed
            out.write(line)
            count += 1

print(f"Saved {count} decks")
EOF
```

## License & Usage

Fetched decklists are used for **non-commercial training only**. The original sources must be credited:

- riftdecks.com decklists
- HuggingFace community datasets (Wysme/riftbound-decks, etc.)

Do not publish the raw dataset. Use only for model fine-tuning.

## Troubleshooting

### "Dataset not found" errors

Some community datasets may go offline or be private. The fetcher will:
1. Report which dataset failed
2. Try fallback sources
3. Still save any successfully fetched decks

### Empty output file

If no decks are saved, check:
- Your network can reach HuggingFace/riftdecks.com
- The datasets exist and are publicly accessible
- The date threshold isn't too restrictive (try removing `--since` temporarily to test)
