import json
from pathlib import Path
from datasets import load_dataset

ds = load_dataset("Wysme/riftbound-cards", split="train")

out_path = Path("data/normalized/cards.jsonl")
out_path.parent.mkdir(parents=True, exist_ok=True)

with open(out_path, "w", encoding="utf-8") as f:
  for row in ds:
    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")