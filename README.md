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
- Source: Riftcodex open REST API (no key required).
- **Storage by set**: Each set has its own directory under `data/raw/<set>/` and `data/normalized/<set>/`.
- Raw API response: `{set}/raw_{set}.json`
- Normalized cards: `{set}/cards.jsonl` (one file per set)
- Combined index: `normalized/cards.jsonl` (all sets together for deck building)
- Set metadata: `normalized/sets.json`
- New sets simply get their own directory; old sets remain accessible. Cards rotate in/out over ~2 years, and the combined index ensures your model can always build with available + future cards.

Fetch script (`fetch_cards.py`):
```bash
# Fetch all configured sets (e.g., origins)
python fetch_cards.py

# Fetch a specific set only
python fetch_cards.py --set origins

# Add new set when it releases:
python fetch_cards.py --set spiritforged  # or any future set name

# Combine multiple sets at once
python fetch_cards.py --set origins spiritforged ancient

# Raw-only mode (skip normalization, useful for debugging)
python fetch_cards.py --raw-only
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

## Data

| Data | Source | Used for | Status |
|---|---|---|---|
| Card database | Riftcodex API | Card table, legality checks | To verify field names |
| Decklists | Public sources (check terms) | Training decks, inclusion rates | To identify sources |
| Game results | TBD | Lift, play rate | Unknown whether public data exists; may need a simulator or self-collected games |

Licensing: Riot owns the card data. Use is limited to non-commercial, personal use. Do not publish or sell the dataset.

## Evaluation

- **Legality rate**: 100% under constrained decoding.
- **Held-out Legends**: overlap with human decks (Jaccard), curve and domain-balance statistics.
- **Diversity**: distinct decks produced per Legend.
- **Scorer validity**: top-valued cards for known Legends should match what experienced players would expect; validate by hand on a few Legends.
- **Later**: win rate against reference decks, once a game engine or game data is available.

## Phases

0. **Environment**: ROCm-enabled PyTorch on Linux or WSL2; load and generate with Qwen 3.5 9B.
1. **Card data**: fetch, normalize, save raw dumps.
2. **Legality engine**: implement and test `check_deck`.
3. **Deck data collection**: fetch real decks from riftdecks.com/HuggingFace for training.

## Fetching Training Decks

To collect real decklists for fine-tuning, use the dedicated fetcher scripts:

### Prerequisites

```bash
pip install -r requirements_fetcher.txt
```

### Usage

Fetch decks posted after October 23, 2026 (Radiance release):

```bash
python build/fetch_decks_from_hf.py --since 2026-10-23
```

Or use the HTML scraper directly (requires network access to riftdecks.com):

```bash
# Install dependencies first
pip install beautifulsoup4 requests lxml

python build/fetch_decks.py --set radiance --threshold 2026-10-23 --count 100
```

### Output

Decks are saved to `data/normalized/riftdecks_decks.jsonl` in JSONL format, compatible with the training pipeline.

See [`build/fetch_decks.py`](build/fetch_decks.py) and [`build/fetch_decks_from_hf.py`](build/fetch_decks_from_hf.py) for detailed usage options.

### Supported Data Sources

- **HuggingFace datasets**: Community decks from `Wysme/riftbound-decks` and other repositories
- **riftdecks.com**: Direct HTML scraping (requires network access)
- **Riftcodex API**: Official card/deck API endpoints if available

### Filtering

All fetched decks can be filtered by:
- Publication date (since `2026-10-23` by default)
- Card set (e.g., `radiance`, `origins`)
- Legend type (optional post-processing)
3. **Training data**: random legal decks (format), human decklists (signal).
4. **Scorer**: presence matrix, linear model, marginal contribution, rule-based reasons.
5. **Fine-tune**: SFT with QLoRA, Legend-held-out evaluation.
6. **Constrained decoding**: rejection sampling first, then the logits processor.
7. **Reranking**: score candidates and attach explanations.
8. **Metrics**: lift and play rate once game data exists.

## Open questions

- Source and terms for decklists.
- Source of game-level results, or whether to build a simulator.
- Exact Riftbound card fields and domain rules for Legends with two domains.
- ROCm support for the RX 7800 XT with QLoRA on the target PyTorch version.
- Whether the sideboard exists in the rules that apply to the target format.

## Repository layout

```
riftdeck/
  README.md
  data/
    raw/           # data/raw/<set>/raw_{set}.json (API dumps per set)
    normalized/
      <set>/       # data/normalized/<set>/cards.jsonl (cards per set)
        origins/
        spiritforged/
      cards.jsonl  # combined index of all sets (deck building)
      sets.json    # set metadata
    decklists/     # human or generated decks
  rules/           # legality engine and tests
  build/           # dataset generation
  scorer/          # presence matrix, scorer, explanations
  train/           # fine-tuning scripts
  decode/          # constrained generation and reranking
  eval/            # metrics
  fetch_cards.py   # card data fetching script
```
