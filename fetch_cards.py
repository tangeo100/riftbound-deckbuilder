#!/usr/bin/env python3
"""Download Riftbound card data CSV from HuggingFace.

Sources: https://huggingface.co/datasets/Wysme/riftbound-cards

This script simply downloads and caches the card CSV files for use by other tools.
"""

import sys
from pathlib import Path


def main():
    """Download cards.csv and card_errata.csv from HuggingFace."""
    
    DATASET_ID = "Wysme/riftbound-cards"
    BASE_URL = f"https://huggingface.co/datasets/{DATASET_ID}/resolve/main/"
    
    files_to_download = ["cards.csv", "card_errata.csv"]
    
    cache_dir = Path("data/raw")
    cache_dir.mkdir(parents=True, exist_ok=True)
    
    for filename in files_to_download:
        url = f"{BASE_URL}{filename}"
        
        # Check if we have a cached version
        cache_path = cache_dir / filename
        if cache_path.exists():
            print(f"[download] Already cached: {cache_path} ({cache_path.stat().st_size} bytes)")
            continue
        
        print(f"[download] Downloading {filename} from HuggingFace...")
        
        try:
            import requests
            
            resp = requests.get(url, timeout=30)
            
            if resp.status_code == 200:
                with open(cache_path, 'wb') as f:
                    f.write(resp.content)
                
                print(f"[download] Downloaded {filename}: {len(resp.content)} bytes")
            else:
                print(f"[download] Failed to download {filename}: HTTP {resp.status_code}")
                sys.exit(1)
                
        except ImportError:
            print("[download] Error: requests library not installed. Installing...")
            import subprocess
            subprocess.check_call([sys.executable, "-m", "pip", "install", "requests"])
            print(f"[download] Retry downloading {filename}...")
            
            try:
                resp = requests.get(url, timeout=30)
                
                if resp.status_code == 200:
                    with open(cache_path, 'wb') as f:
                        f.write(resp.content)
                    
                    print(f"[download] Downloaded {filename}: {len(resp.content)} bytes")
                else:
                    print(f"[download] Failed to download {filename}: HTTP {resp.status_code}")
                    sys.exit(1)
                    
            except Exception as e:
                print(f"[download] Error downloading {filename}: {type(e).__name__}: {e}")
                sys.exit(1)
        except Exception as e:
            print(f"[download] Error downloading {filename}: {type(e).__name__}: {e}")
            sys.exit(1)
    
    # Verify files were downloaded
    missing = [f for f in files_to_download if not (cache_dir / f).exists()]
    if missing:
        print(f"[error] Missing files after download attempt: {missing}")
        sys.exit(1)
    
    print("\nDone! Cards are ready to use.")
    return 0


if __name__ == "__main__":
    exit(main())
