# riftdeck

A fine-tuned language model that builds legal Riftbound decks for a given Legend, plus an interpretable scorer that assigns each card a value and explains why it belongs in the deck.

Status: design / pre-implementation.

## Goals

1. **Generate legal decks.** Given a Legend, produce a complete, rule-valid deck: Legend, Chosen Champion, 40-card Main Deck, 12 Runes, 3 Battlefields.
2. **Make the choices explainable.** Each card in a generated deck has a value and a reason, computed by a scorer that is interpretable by construction, not by inspecting the language model.
3. **Measure card power.** Report inclusion, lift (win-rate contribution), and play rate, with sample sizes, rather than a single opaque score.

## Scope (v1)

- Multiple Riftbound sets supported simultaneously (Origins, Spiritforged, future releases).
- Cards organized by set: `data/normalized/<set>/cards.jsonl`.
- Combined index at `data/normalized/cards.jsonl` for cross-set deck building.
- Sets rotate over ~2 years; old cards remain accessible until manually removed or overwritten.

## Deck structure

| Component | Count | Constraint |
|---|---|---|
| Legend | 1 | Defines the domain identity of the deck |
| Chosen Champion | 1 | A champion unit matching the Legend; counts as one of the 40 main deck cards |
| Main Deck | 40 | 39 cards + Chosen Champion. Every card's domains must be within the Legend's domains. Max 3 copies of any card. |
| Runes (rune deck) | 12 | Domains must be within the Chosen Champion's domain identity |
| Battlefields | 3 | Each with a unique name |

Source: Riftbound core rules (deck construction) and tournament deck-building rules. A sideboard appeared in one third-party source but is not in the core rules; it is excluded from v1.

## Generation pipeline

The model generates the deck in a fixed order. Each step narrows the next:

1. **Legend** (given as input)
2. **Chosen Champion**
3. **Battlefields**
4. **Runes**
5. **Main Deck** (39 cards + Chosen Champion)

Output is a deterministic serialization so the structure is learned consistently:

```
LEGEND: <name>
CHAMPION: <name>
BATTLEFIELDS: <name> | <name> | <name>
RUNES: <count>x <rune> ...
MAIN:
<count>x <card>
...
```

### Constrained decoding

Legality is enforced during generation, not hoped for:

- Only domains allowed by the Legend or Champion can be emitted.
- Cards already at 3 copies are masked.
- Section sizes are enforced (exactly 40 main, 12 runes, 3 battlefields).

Implementation plan: start with rejection sampling (generate, check, retry) as a baseline, then move to a token-level logits processor over a trie of card names.

## Components

### 1. Card data
- **Source**: Static CSV from HuggingFace dataset `Wysme/riftbound-cards` (downloaded once, cached locally). Direct API calls to riftcodex.com are unavailable; we use the cached CSV as our authoritative source.
- **Storage by set**: Each set has its own directory under `data/normalized/<set>/`.
- Raw CSV cache: `data/raw/cards.csv` and `data/raw/card_errata.csv` (downloaded from HuggingFace)
- Normalized cards: `{set}/cards.jsonl` (one file per set)
- Combined index: `data/normalized/cards.jsonl` (all sets together for deck building)
- Set metadata: `data/normalized/sets.json`
- New sets simply get their own directory; old sets remain accessible. Cards rotate in/out over ~2 years, and the combined index ensures your model can always build with available + future cards.

Fetch script (`fetch_cards.py`):
```bash
# Fetch all configured sets (Origins, Spiritforged, Unleashed, Vendetta, Radiance)
python fetch_cards.py

# Download fresh from HuggingFace if cache is missing
python fetch_cards.py --download

# Fetch a specific set only
python fetch_cards.py --set origins

# Add new set when it releases:
python fetch_cards.py --set unleashed

# Combine multiple sets at once
python fetch_cards.py --set origins spiritforged unleashed

# Raw-only mode (skip normalization, useful for debugging)
python fetch_cards.py --download  # downloads CSV but doesn't normalize
```

### 2. Legality engine
- A pure-Python `check_deck` function that returns a list of human-readable errors.
- Used for training-data filtering, constrained-decoding validation, and evaluation.
- Unit-tested against known legal decks and deliberately illegal ones.

### 3. Generator
- Qwen 3.5 9B, fine-tuned with QLoRA (or LoRA) via SFT on legal decks.
- Input: the Legend (and optionally a short card-pool description).
- Output: the serialized deck above.
- Held-out evaluation splits by Legend, not by deck, to avoid memorization.

### 4. Interpretable scorer
- An additive model over a deck:

  `score(deck | legend) = Σ v(card | legend) + Σ s(i, j | legend) + structural terms`

  - `v`: per-card value for the Legend.
  - `s`: sparse pairwise synergy, reported separately.
  - Structural terms: mana curve deviation and domain balance.
- Linear or factorization-machine model, so per-card attribution is exact.
- Explanations are computed from the scorer:
  - **Per-card value**, with sample size.
  - **Marginal contribution**: score change from swapping the card for the best legal alternative.
  - **Top synergy pairs** in the deck.
  - **Rule-based reasons**: curve, domain balance, copy limits.

### 5. Reranking and guidance
- v1: generate N legal decks, score them, return the best with its explanation.
- Later: guide decoding or fine-tune on high-scoring decks.

## Card power metrics

| Metric | Definition | Role |
|---|---|---|
| Inclusion rate | Share of Legend decks that run the card | Context: how the card is used |
| Lift | Shrunk difference in win rate, games with the card minus games without it, per Legend | Primary power signal |
| Play rate when drawn | How often the card is cast once drawn | Explains outliers: powerful but hard to use vs. weak |

- Lift is computed per Legend and shrunk toward the Legend average (empirical Bayes or a prior) for low-sample cards.
- Sample sizes are reported beside every value.
- The main view is a scatter of lift against inclusion. A raw "win rate : inclusion" ratio is not used because it is unstable for rarely played cards.
- Inclusion-based values are labeled as such and are not presented as strength.

## Data Sources

| Data | Source | Used for | Notes |
|---|---|---|---|
| Card database | HuggingFace `Wysme/riftbound-cards` (CSV) | Card table, legality checks, scoring | Downloaded once and cached; includes errata corrections |
| Decklists | riftatlas.com | Training decks, inclusion rates | Public community decks; polite crawler with rate limiting |
| Game results | TBD | Lift, play rate | Unknown whether public data exists; may need a simulator or self-collected games |
| Banned cards | `rules/banned_cards.json` | Legality enforcement | Currently empty; add banned cards as needed |

Licensing: Riot owns the card data. Use is limited to non-commercial, personal use. Do not publish or sell the dataset. Riftatlas.com decks are user-submitted content subject to their Terms of Service.

## Evaluation

- **Legality rate**: 100% under constrained decoding.
- **Held-out Legends**: overlap with human decks (Jaccard), curve and domain-balance statistics.
- **Diversity**: distinct decks produced per Legend.
- **Scorer validity**: top-valued cards for known Legends should match what experienced players would expect; validate by hand on a few Legends.
- **Later**: win rate against reference decks, once a game engine or game data is available.

## Phases

0. **Environment setup**: ROCm-enabled PyTorch on Linux or WSL2; load and generate with Qwen 3.5 9B
1. **Card data**: Fetch, normalize, save raw dumps from HuggingFace dataset `Wysme/riftbound-cards`
2. **Legality engine**: Implemented `check_deck` with ban list support and domain validation
3. **Training decks**: Synthetic deck generation via `build/generate_decks.py`; optionally add real decks from riftatlas.com

## Training Deck Generation

We generate synthetic legal decks to train the model. You can also add real decklists from riftatlas.com.

### Generate Synthetic Legal Decks

```bash
python build/generate_decks.py --count 5000
```

This creates structurally-valid decks with the legality engine checking each one.

**Output**: `data/normalized/training_decks.jsonl`

### Fetch Real Decks from riftatlas.com (optional)

See [`FETCHER_README.md`](FETCHER_README.md) for instructions on fetching real decklists from riftatlas.com and combining them with synthetic data.

### Combining Decks

You can combine generated and real deck data:

```bash
cat \
    riftatlas_data/decks.jsonl \
    data/normalized/training_decks.jsonl \
    > data/normalized/all_training_data.jsonl
```

Use this combined file for fine-tuning your model.
3. **Training data**: random legal decks (format), human decklists (signal).
4. **Scorer**: presence matrix, linear model, marginal contribution, rule-based reasons.
5. **Fine-tune**: SFT with QLoRA, Legend-held-out evaluation.
6. **Constrained decoding**: rejection sampling first, then the logits processor.
7. **Reranking**: score candidates and attach explanations.
8. **Metrics**: lift and play rate once game data exists.

## Open questions

- **Decklist sources**: Currently using synthetic deck generation; real decks from riftatlas.com can be added.
- **Game-level results**: Unknown whether public data exists; may need a simulator or self-collected games for lift/play rate metrics.
- **Exact Riftbound card fields and domain rules**: Need to verify field names in the HuggingFace CSV dataset.
- **ROCm support**: Verify ROCm compatibility for RX 7800 XT with QLoRA on target PyTorch version (AMD).
- **Sideboard format**: Verify whether sideboard exists in the official tournament rules that apply to the target format.

## Repository layout

```
riftbound-deckbuilder/
  README.md                      # This file
  FETCHER_README.md              # Fetching real decks from riftatlas.com
  
  config.py                      # Project configuration (sets, deck limits)
  requirements.txt               # All dependencies (core + fetcher)
  requirements_fetcher.txt       # Dependencies for fetcher scripts only

# Note: Playwright browsers must be installed separately after pip install
#     playwright install chromium
  
  fetch_cards.py                 # Download and normalize cards from HuggingFace
  check_db.py                    # Utility script to inspect the card database
  
  data/
    models.py                    # Data models (Card, Deck, etc.)
    normalized/
      cards.jsonl                # Combined index of all sets
      sets.json                  # Set metadata and card counts
      <set>/                     # Per-set directories:
        origins/cards.jsonl
        spiritforged/cards.jsonl
        unleashed/cards.jsonl
        vendetta/cards.jsonl
        radiance/cards.jsonl
  
  riftatlas_data/                # Fetched decks from riftatlas.com
    decks.jsonl                  # Combined decklists in JSONL format
    state.jsonl                  # State tracking (visited decks, status)
    raw/                         # Raw HTML for each fetched deck
    
  build/
    fetch_decks.py               # Web crawler using Playwright
    generate_decks.py            # Generate synthetic legal decks
    generate_training_data.py    # Simple synthetic deck generator
  
  scorer/                        # Card scoring and explanations (TBD)
  rules/
    check_deck.py                # Legality engine with ban list validation
    banned_cards.json            # Currently banned cards configuration
    test_check_deck.py           # Unit tests for legality engine
```

## Quick Reference

### Card Data

- **Download cards from HuggingFace** (if cache missing): `python fetch_cards.py --download`
- **Fetch all sets** (cached or fresh): `python fetch_cards.py`
- **Fetch specific set**: `python fetch_cards.py --set origins`
- **Multiple sets**: `python fetch_cards.py --set origins spiritforged unleashed`
- **Inspect database**: `python check_db.py`

### Deck Fetching

- **Fetch real decks** from riftatlas.com: `python build/fetch_decks.py --max-decks 50`
- **Status check**: `python build/fetch_decks.py --status`
- **Retry empty/error pages**: `python build/fetch_decks.py --max-decks 20 --retry-empty --retry-errors`

### Synthetic Training Data

- **Generate synthetic legal decks**: `python build/generate_decks.py --count 5000`

### Legality Engine

- **Check a deck programmatically**: Import from `rules.check_deck` and use `DeckBuilder.validate()`
- **Banned cards config**: Edit `rules/banned_cards.json` to add banned card names
