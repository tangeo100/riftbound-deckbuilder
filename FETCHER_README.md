# Fetching Real Training Decks

This repository collects real Riftbound decklists from riftatlas.com for training your language model.

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements_fetcher.txt
```

### 2. Fetch decks from riftatlas.com

```bash
python build/fetch_decks.py --max-decks 50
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
- Rate-limited: 3 second delays between requests
- Stops automatically on captchas or blocked pages
- Saves raw HTML for each deck in `riftatlas_data/raw/`

## Files

| File | Purpose |
|------|---------|
| `build/fetch_decks.py` | Main web crawler (uses Playwright) |
| `fetch_cards.py` | Downloads card CSV from HuggingFace |
| `requirements_fetcher.txt` | Python dependencies (Playwright, requests) |
| `rules/check_deck.py` | Legality engine with ban list checks |
| `rules/banned_cards.json` | Currently banned cards config |

## Output

- **riftatlas_data/decks.jsonl** - Fetched decklists in JSONL format
- Each line: `{url, fetched_at, cards, uncounted_known, raw_file}`

## Output

- **riftatlas_data/decks.jsonl** - Fetched decklists in JSONL format
- Each line: `{url, fetched_at, cards, uncounted_known, raw_file}`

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
