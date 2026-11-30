"""把 dara/model.json 上傳到 DynamoDB（deploy.ps1 會自動呼叫；fit_model.py --upload 也會做同樣的事）。

  python experiments/upload_model.py [--table 表名]
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.config import load_config, price_per_worker_hour  # noqa: E402
from common.store import Store  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--table")
a = ap.parse_args()
cfg = load_config()
table = a.table or cfg.get("dara_table")
if not table:
    raise SystemExit("請用 --table 指定，或先部署讓 config.json 有 dara_table")
model = json.loads((ROOT / "dara" / "model.json").read_text(encoding="utf-8"))
if not model.get("price_per_worker_hour"):
    model["price_per_worker_hour"] = price_per_worker_hour(cfg)
Store(table, cfg.get("region"), cfg.get("profile")).put_model(model)
print(f"已上傳模型 {model.get('version')}（${model['price_per_worker_hour']}/worker-hour）到 {table}")
