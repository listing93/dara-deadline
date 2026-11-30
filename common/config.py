"""讀取專案設定。

筆電上的腳本讀專案根目錄的 config.json；
Lambda 上沒有 config.json，改讀環境變數（FARM_ID、QUEUE_ID、TABLE_NAME ...）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"


def load_config() -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        # utf-8-sig：容忍 PowerShell 寫出的 BOM
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    env_map = {
        "AWS_REGION": "region",
        "FARM_ID": "farm_id",
        "QUEUE_ID": "queue_id",
        "FLEET_ID": "fleet_id",
        "TABLE_NAME": "dara_table",
    }
    for env, key in env_map.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def price_per_worker_hour(cfg: dict, market: str | None = None) -> float:
    prices = cfg.get("price_per_worker_hour", {})
    if isinstance(prices, (int, float)):
        return float(prices)
    return float(prices.get(market or cfg.get("fleet_market", "spot"), 0.0))
