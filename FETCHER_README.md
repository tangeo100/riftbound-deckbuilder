# Fetching Real Training Decks from riftatlas.com

This repository includes scripts to collect real Riftbound decklists for training your language model. The fetched decks are saved in JSONL format, compatible with the existing training pipeline.

## Quick Start

### Install dependencies

```bash
pip install -r requirements_fetcher.txt
```

### Fetch decks from riftatlas.com

```bash
# One-liner using the main fetcher script (web crawler)
python build/fetch_decks.py --max-decks 50 --cards cards.csv

# Or run in probe mode to inspect discovered deck links
python build/fetch_decks.py --probe
```

### Output

Decks are saved to: `riftatlas_data/decks.jsonl`

This file is ready to be used with the training pipeline or for validation tests.

## How It Works

The fetcher uses a web crawler (Playwright-based) to scrape decklists from riftatlas.com:

1. **Web crawling** - Uses Playwright to render JavaScript-rendered pages
2. **Robots.txt compliance** - Checks robots.txt and skips disallowed URLs
3. **Polite scraping** - Identifies itself with a contact address in the User-Agent
4. **Rate limiting** - Waits 3 seconds between requests
5. **Caching** - Caches every page, resumes where it left off, never refetches
6. **Error handling** - STOPS on 401/403/429 or captcha pages

All fetched decks are filtered by:
- Card set validation (ensures compatibility with your card database via cards.csv)
- Structural validation (complete deck components)

## Available Fetcher Scripts

### `build/fetch_decks.py`
Web crawler for riftatlas.com. Uses Playwright to render JavaScript and scrape public community decks.

**Setup:**
```bash
pip install playwright && playwright install chromium
```

**Usage:**
```bash
python build/fetch_decks.py \
    --max-decks 50       # Max decks per run (set -1 for unlimited)
    --cards cards.csv    # Optional: filter by known card names
```

**Probe mode** (discover deck links):
```bash
python build/fetch_decks.py --probe
```

## Combining Fetched and Generated Decks

After fetching real decks, you can combine them with synthetically generated ones:

```bash
# Generate synthetic legal decks
python build/generate_decks.py --count 5000

# Fetch real decks from riftatlas.com
python build/fetch_decks.py --max-decks 100

# Combined training file (if you want both):
cat \
    riftatlas_data/decks.jsonl \
    data/normalized/training_decks.jsonl \
    > data/normalized/all_training_data.jsonl
```

## Notes on Rate Limiting

The crawler includes built-in rate limiting and stops automatically if it encounters:
- 401/403/429 HTTP errors
- Captcha or bot-check pages
- Access denied responses

To avoid being blocked:
- Use reasonable `--max-decks` limits
- Consider increasing the `DELAY` constant in the script (default: 3 seconds)
- Don't run multiple instances simultaneously

## License & Usage

Fetched decklists are used for **non-commercial training only**. The original source must be credited:

- riftatlas.com decklists

Do not publish the raw dataset. Use only for model fine-tuning.

## Troubleshooting

### "BLOCKED" errors

The crawler stopped because it detected a bot-check page or error response. Check:
1. You're not exceeding rate limits (reduce `--max-decks`)
2. The site isn't showing captchas
3. Your network can reach riftatlas.com

### No decks found in output

Check:
1. Playwright is installed and Chromium is available
2. The deck list URL (`https://riftatlas.com/decks`) is accessible
3. Deck selector patterns match the current site structure (adjust `DECK_LINK_RE` if needed)

### Empty output file

If no decks are saved, verify:
- Playwright can render the page and extract deck content
- The cards.csv file matches the card names used by riftatlas.com
- The date threshold isn't too restrictive (remove `--since` temporarily to test)
