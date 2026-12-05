# Riftbound Deck Builder - Complete Training Guide

This guide documents the full workflow for setting up, training, and evaluating your Riftbound deck builder model on an AMD Radeon RX 7800 XT.

## Table of Contents

1. [Quick Start](#quick-start)
2. [AMD ROCm Setup](#amd-rocm-setup)
3. [Data Gathering](#data-gathering)
4. [Training the Model](#training-the-model)
5. [Evaluation](#evaluation)
6. [Troubleshooting](#troubleshooting)

---

## Quick Start

If you want to get running quickly (CPU mode first, GPU later):

```bash
# 1. Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install base dependencies (no ML yet)
pip install requests numpy pandas pyarrow pytest pytest-cov

# 3. Test the system is ready
python -c "import torch; print('PyTorch:', torch.__version__)"

# 4. Fetch card data
python fetch_cards.py --set origins

# 5. Train model (initially slower on CPU, switch to ROCm later)
cd train && python train.py && cd ..
```

---

## AMD ROCm Setup for Smooth Training

### Step 1: Install System-Level ROCm

**Important:** ROCm requires system-level installation, not just pip packages.

For Ubuntu/Debian-based systems:

```bash
# Add ROCm repository (follow AMD's official instructions)
curl https://rocm-repo.radeon.com/apt.key | sudo apt-key add -
echo "deb http://download.amd.com/repos/debs/ubuntu/$(lsb_release -cs)/amd-rocm-${ROCM_VERSION:-6.1} compute pytorch" | sudo tee /etc/apt/sources.list.d/amd-rocm.list

# Update and install ROCm packages
sudo apt-get update
sudo apt-get install rocm-6.1 rocminfo hip-dev

# Verify ROCm is working
rocminfo | grep "Accelerated computing enabled:"
```

For other distributions or manual installation, see [ROCm Installation Guide](https://rocm.docs.amd.com/en/latest/start/install.html)

### Step 2: Verify GPU Detection

```bash
# Check that your AMD GPU is detected
rocminfo
# Should show your RX 7800 XT with ROCM support

# Or use hsa-rocr-tools (ROCm's equivalent of nvidia-smi):
# rocm-smi
```

### Step 3: Install PyTorch with ROCm Wheels

**Important:** This step must be done AFTER installing system-level ROCm packages.

```bash
# Create and activate venv
python3 -m venv .venv
source .venv/bin/activate

# Install base dependencies first (works on any platform)
pip install requests numpy pandas pyarrow pytest pytest-cov

# Install PyTorch with ROCm wheels (not the default pip index)
pip install torch torchvision torchaudio --extra-index-url https://download.pytorch.org/whl/rocm6.1

# Verify PyTorch is using ROCm/GPU
python -c "import torch; print('CUDA available:', torch.cuda.is_available()); print('Device:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
```

Expected output should show GPU device name and `torch.cuda.is_available()` = `True`

### Step 4: Install Remaining ML Dependencies

```bash
pip install transformers peft datasets accelerate
```

---

## Data Gathering

Before training, we need to gather card data from the Riftcodex API.

### Fetch Card Database

```bash
python fetch_cards.py --set origins
```

This will create:
- `data/raw/origins/raw_origins.json` - Raw API response for Origins set
- `data/normalized/origins/cards.jsonl` - Normalized cards for Origins only
- `data/normalized/cards.jsonl` - Combined index of ALL sets (for deck building)
- `data/normalized/sets.json` - Set metadata

### Verify Data Was Fetched

```bash
# Check combined card count (includes all sets)
wc -l data/normalized/cards.jsonl

# Check Origins-specific cards only
wc -l data/normalized/origins/cards.jsonl

# View first few cards from combined index
head -5 data/normalized/cards.jsonl
```

### Optional: Fetch Additional Sets

As new sets release (every 2-3 months), fetch them individually:

```bash
# Fetch a single new set
python fetch_cards.py --set spiritforged

# Fetch multiple sets at once
python fetch_cards.py --set origins spiritforged ancient

# The combined index automatically includes all fetched sets
```

### Viewing Cards by Set

```bash
# All cards from Origins
cat data/normalized/origins/cards.jsonl

# All cards (old + new sets) for deck building
cat data/normalized/cards.jsonl
```

---

## Training the Model

### Step 1: Prepare Training Data

Generate some random legal decks for initial fine-tuning (or use human-deck examples if available):

```bash
cd build
python generate_decks.py
```

This will create synthetic training data in `build/generated_decks/`.

### Step 2: Configure Training

Edit `train/config.py` to set:
- Model hyperparameters
- Batch size (start small, e.g., 2 for AMD GPU)
- Number of epochs
- Learning rate schedule

### Step 3: Run Fine-Tuning

```bash
cd train
python train.py --model qwen3.5:9b --lora-config train/configs/qlora.yaml

# Or use a quick training run first:
python train.py --model qwen3.5:9b --epochs 1 --batch-size 2
```

### Step 4: Monitor Training

Training logs will show:
- Loss curves per epoch
- GPU memory usage (if ROCm working correctly)
- Batch processing speed

Expected training time on RX 7800 XT:
- Qwen 3.5 9B: ~2-5 hours for a single epoch with batch size 2

### Step 5: Save Fine-Tuned Model

After training completes, the fine-tuned model will be saved to `train/checkpoints/`.

---

## Evaluation

Once you have a fine-tuned model, evaluate its deck-building capabilities.

### Run Evaluation on Held-out Legends

```bash
cd eval
python evaluate.py --model train/checkpoints/best.pt --legends test_legends.json
```

This will output:
- Generation success rate (should be 100% with constrained decoding)
- Jaccard similarity to human decks
- Curve and domain balance statistics
- Deck diversity metrics

### Generate Sample Decks

Test the model on a few Legends:

```bash
python generate_sample_decks.py --model train/checkpoints/best.pt --legends Fire Water Earth
```

Output will show:
- LEGEND: <name>
- CHAMPION: <name>
- BATTLEFIELDS: ...
- RUNES: ...
- MAIN: <cards>

### Analyze Generated Decks

Check if generated decks are legal and sensible:

```bash
python eval/analyze_decks.py --decks eval/generated/*.json
```

Reports include:
- Legality check results
- Per-Legend performance metrics
- Comparison to human-played deck patterns

---

## Troubleshooting

### PyTorch Training is Slow / Not Using GPU

**Problem:** Training runs on CPU instead of ROCm.

**Solution:** Verify your ROCm installation:

```bash
python -c "import torch; print('CUDA:', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'No CUDA')"
```

If this shows `False`, re-install PyTorch with ROCm wheels (see AMD ROCm Setup above).

### Out of Memory Errors

**Problem:** Batch size too large for 16GB VRAM.

**Solution:** Reduce batch size and use gradient checkpointing:

```python
# In your training config
"batch_size": 2,  # Start very small on AMD GPU
"gradient_checkpointing": true
```

### Constrained Decoding Fails

**Problem:** Model generates illegal decks.

**Solution:** 
1. Check legality engine implementation in `rules/check_deck.py`
2. Increase generation temperature for more diverse outputs
3. Use rejection sampling (generate N, keep best legal) as fallback

### Legality Engine Returns False Positives

**Problem:** `check_deck()` says a deck is illegal but it looks valid.

**Solution:** Verify domain rules and legend-champion mappings match the actual game rules. Update `rules/check_deck.py` if needed.

---

## Next Steps After Training

1. **Generate decks for all Legends** - Test model across the full Legend roster
2. **Evaluate per-Legend performance** - Find weak Legends that need more data or tuning
3. **Create human-deck baseline** - Collect real competitive decklists to compare against
4. **Experiment with different fine-tuning approaches** - Compare QLoRA vs LoRA vs full fine-tuning

---

## Performance Benchmarks (RX 7800 XT, 16GB VRAM)

These are approximate benchmarks for reference:

| Operation | Estimated Time |
|-----------|----------------|
| Fine-tune Qwen 9B (QLoRA, 1 epoch) | ~3-5 hours |
| Evaluate on 10 Legends | ~10 minutes |
| Generate single deck sample | < 5 seconds |
| Full evaluation pipeline | ~1 hour for all tasks |

Speed will vary based on your system configuration.

---

## Contact & Resources

- [ROCm Documentation](https://rocm.docs.amd.com/)
- [PyTorch ROCm Installation](https://pytorch.org/get-started/locally/)
- [Riftcodex API](https://riftcodex.com/api) (card data source)

If you encounter issues not covered here, check the logs in `train/logs/` for error messages.
