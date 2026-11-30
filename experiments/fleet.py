"""Fleet 小工具。

  python experiments/fleet.py status                 # 看 fleet 設定、worker 數、與 queue 的關聯
  python experiments/fleet.py use spot|on-demand|both  # EXP03：切換由哪個 fleet 接工作
  python experiments/fleet.py set-max 8              # 改主要 fleet 的最大 worker 數（--fleet on-demand 改另一個）
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.config import load_config  # noqa: E402
from common.deadline_utils import Deadline  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("use"); p.add_argument("market", choices=["spot", "on-demand", "both"])
    p = sub.add_parser("set-max"); p.add_argument("max", type=int)
    p.add_argument("--fleet", choices=["spot", "on-demand"], default="spot")
    args = ap.parse_args()

    cfg = load_config()
    dl = Deadline(cfg["farm_id"], cfg["queue_id"], cfg.get("region"), cfg.get("profile"))
    fleets = {"spot": cfg["fleet_id"]}
    if cfg.get("fleet_id_ondemand"):
        fleets["on-demand"] = cfg["fleet_id_ondemand"]

    if args.cmd == "status":
        assoc = {a["fleetId"]: a["status"] for a in dl.fleet_associations()}
        for name, fid in fleets.items():
            f = dl.get_fleet(fid)
            market = (f.get("configuration", {}).get("serviceManagedEc2", {})
                      .get("instanceMarketOptions", {}).get("type"))
            workers = Counter(w["status"] for w in dl.fleet_workers(fid))
            print(f"[{name}] {f['displayName']} ({fid})")
            print(f"   market={market} min={f['minWorkerCount']} max={f['maxWorkerCount']} "
                  f"目前 worker={f.get('workerCount')} 目標={f.get('targetWorkerCount')}")
            print(f"   queue 關聯={assoc.get(fid, '未關聯')}  worker 狀態={dict(workers)}")
    elif args.cmd == "use":
        if "on-demand" not in fleets:
            raise SystemExit("config.json 沒有 fleet_id_ondemand")
        dl.set_fleet_association(fleets["spot"], args.market in ("spot", "both"))
        dl.set_fleet_association(fleets["on-demand"], args.market in ("on-demand", "both"))
        print(f"已切換：{args.market}")
    elif args.cmd == "set-max":
        dl.set_fleet_max(fleets[args.fleet], args.max)
        print(f"{args.fleet} fleet 最大 worker 數 = {args.max}")


if __name__ == "__main__":
    main()
