# AMD Radeon GPU Setup Instructions (ROCm)

This guide is specifically for training on AMD RX 7800 XT using PyTorch ROCm builds.

## Prerequisites

### 1. Install ROCm

For Linux (Ubuntu/Debian-based):
```bash
# Add ROCm repository
wget -q https://download.amd.com/incubator/rocm/repo-setup.sh
sudo chmod +x repo-setup.sh
sudo bash repo-setup.sh

# Or use your distro's package manager:
# Ubuntu 22.04+:
# sudo apt-get update
# sudo apt-get install rocm-6.1
```

### 2. Verify ROCm Installation

```bash
rocminfo
# or
rocm-smi  # Similar to nvidia-smi, shows AMD GPU status
```

### 3. Install PyTorch with ROCm

**Option A: Using pip (recommended for most users)**

First, install base ROCm dependencies:
```bash
pip install torch --index-url https://download.pytorch.org/whl/rocm6.1
pip install torchvision torchaudio --index-url https://download.pytorch.org/whl/rocm6.1
```

**Option B: Using conda (if you use Anaconda)**

```bash
conda create -n riftbound python=3.10 pytorch torchvision torchaudio pytorch-cuda=5.6 -c pytorch-rocm-6.1 -c nvidia
conda activate riftbound
```

### 4. Verify PyTorch is using ROCm

```bash
python -c "import torch; print('CUDA available (PyTorch uses ROCm):', torch.cuda.is_available()); print('Device:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'No GPU')"
```

## Installation Order

1. Create venv: `python3 -m venv .venv` and activate it
2. Install non-ML dependencies first:
   ```bash
   pip install requests numpy pandas pyarrow pytest pytest-cov
   ```
3. Install PyTorch with ROCm wheel (uncomment line in requirements.txt):
   ```bash
   pip install torch --index-url https://download.pytorch.org/whl/rocm6.1
   ```
4. Install remaining ML packages:
   ```bash
   pip install transformers peft datasets accelerate
   ```

## Alternative: Start CPU-First, Switch Later

If you don't have ROCm installed yet, you can start with CPU-only builds and switch later:

```bash
# Initial install (CPU or whatever pip finds first)
pip install -r requirements.txt

# Verify it works with CPU
python -c "import torch; print('PyTorch available:', torch.__version__)"

# When ready to use GPU, re-install PyTorch with ROCm
pip uninstall torch torchvision torchaudio -y
pip install torch --index-url https://download.pytorch.org/whl/rocm6.1
pip install torchvision torchaudio --index-url https://download.pytorch.org/whl/rocm6.1
```

## Troubleshooting

### "No module named 'torch'"
- Make sure you're activating the venv after installing ROCm
- Or reinstall PyTorch with the ROCm index

### ROCM not found by torch
- Verify `rocminfo` works at system level before installing pip packages

### Memory issues on RX 7800 XT (16GB VRAM)
- Use gradient checkpointing: enable in your training code
- Batch sizes may need to be smaller than NVIDIA equivalents

## Reference Links

- ROCm Documentation: https://rocm.docs.amd.com/
- PyTorch ROCm Wheels: https://pytorch.org/get-started/locally/ (select ROCm)
- AMD HIP Library: https://www.amd.com/en/support/graphics/amd-radeon-xxg-series
