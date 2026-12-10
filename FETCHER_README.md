# Fetching Real Training Decks

This repository collects real Riftbound decklists from riftatlas.com for training your language model.

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

### 2. Probe the site first (recommended)

Check what deck links are discoverable before fetching:

```bash
python build/fetch_decks.py --probe
```

### 3. Fetch decks from riftatlas.com

```bash
# Fetch 50 decks per legend (default behavior)
python build/fetch_decks.py --max-decks-per-legend 50

# Fetch only a specific legend (e.g., riven-the-exile)
python build/fetch_decks.py --max-decks-per-legend 50 --legend riven-the-exile

# Probe to see discovered links without fetching
python build/fetch_decks.py --max-decks-per-legend 50 --probe

# Fetch with retries for empty/error pages
python build/fetch_decks.py --max-decks-per-legend 20 --retry-empty --retry-errors
```

That's it! Decks are saved to `riftatlas_data/decks.jsonl`.

### Combine with synthetic data (optional)

```bash
cat \
    riftatlas_data/decks.jsonl \
    data/normalized/training_decks.jsonl \
    > data/normalized/all_training_data.jsonl
```

## How It Works

- Uses Playwright to scrape riftatlas.com (handles JavaScript rendering)
- Respects `robots.txt` before crawling
- **Note**: If the site blocks you, run the probe command first: `python build/fetch_decks.py --probe`
- Rate-limited: 3+ second delays between requests (adjusted based on site's crawl delay)
- Stops automatically on captchas, bot-check pages, or 401/403/429 errors
- Saves raw HTML for each deck in `riftatlas_data/raw/`
- State tracking via `riftatlas_data/state.jsonl` prevents duplicate fetching across runs

## Files

| File | Purpose |
|------|---|
| `build/fetch_decks.py` | Web crawler using Playwright to scrape riftatlas.com |
| `fetch_cards.py` | Downloads card CSV from HuggingFace dataset `Wysme/riftbound-cards` |
| `config.py` | Project configuration (sets, deck limits, data paths) |
| `requirements.txt` | All Python dependencies (core + fetcher combined) |
| `rules/check_deck.py` | Legality engine with ban list checks and domain validation |
| `rules/banned_cards.json` | Config file for currently banned cards |
| `data/models.py` | Data models for Card and Deck structures |

## Output Files

- **riftatlas_data/decks.jsonl** - Fetched decklists in JSONL format
  - Each line: `{url, fetched_at, cards, uncounted_known, raw_file}`
- **riftatlas_data/raw/** - Raw HTML for each fetched deck (stored as `.txt` files)
- **riftatlas_data/state.jsonl** - State tracking file that remembers which decks have been visited
  - Prevents duplicate fetching across runs
  - Records: status (`ok`, `empty`, `robots`, `error`) and last visit timestamp

## Troubleshooting

### "BLOCKED" error

You hit a captcha or blocked page. To fix:
- Reduce `--max-decks` (e.g., 20 instead of 50)
- Close other instances running the crawler
- Wait and try again

### No decks found

Check:
1. Playwright installed: `pip install playwright && playwright install chromium`
2. riftatlas.com is accessible from your network
3. Deck selector patterns match site structure
