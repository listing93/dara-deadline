#!/usr/bin/env python3
"""Fleet 上限工具（改的是 Deadline Cloud fleet 的 min/max worker 數）。

  python experiments/fleet.py show              # 看目前每個 fleet 的 worker 數與上限
  python experiments/fleet.py set-max 4         # 主要 fleet（config 的 fleet_id）上限設 4
  python experiments/fleet.py set-max 4 --market on-demand
  python experiments/fleet.py zero              # 收工：所有 fleet 的 min/max 都設 0（不會再開任何機器）
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def set_max(cfg, market, n):
    if C.asg_mode(cfg):
        name = C.asg_for(cfg, market)
        asc = C.session(cfg).client("autoscaling")
        kw = dict(AutoScalingGroupName=name, MaxSize=n)
        if n == 0:
            kw.update(MinSize=0, DesiredCapacity=0)
        asc.update_auto_scaling_group(**kw)
        C.log(f"ASG {market}（{name}）max = {n}" + ("，desired = 0" if n == 0 else ""))
        return
    fid = C.fleet_ids(cfg).get(market)
    if not fid:
        sys.exit(f"config.json 沒有 {market} 的 fleet id")
    C.deadline(cfg).update_fleet(farmId=cfg["farm_id"], fleetId=fid, minWorkerCount=0, maxWorkerCount=n)
    C.log(f"fleet {market}（{fid}）上限設為 {n}")


def use_only(cfg, market, n):
    """EXP03: only the chosen fleet may start workers."""
    for mk in C.fleet_ids(cfg):
        set_max(cfg, mk, n if mk == market else 0)


def show(cfg):
    if C.asg_mode(cfg):
        asc = C.session(cfg).client("autoscaling")
        for mk in C.fleet_ids(cfg):
            name = C.asg_for(cfg, mk)
            if not name:
                continue
            g = asc.describe_auto_scaling_groups(AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
            print(f"  {mk:<9} ASG {name}: desired={g['DesiredCapacity']} max={g['MaxSize']} "
                  f"instances={C.asg_count(cfg, mk)}")
        return
    d = C.deadline(cfg)
    for mk, fid in C.fleet_ids(cfg).items():
        f = d.get_fleet(farmId=cfg["farm_id"], fleetId=fid)
        print(f"  {mk:<9} {f['displayName']:<20} status={f.get('status')} workers={f.get('workerCount')} "
              f"min={f.get('minWorkerCount')} max={f.get('maxWorkerCount')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "set-max", "zero"])
    ap.add_argument("n", type=int, nargs="?")
    ap.add_argument("--market", default=None, choices=["spot", "on-demand"])
    a = ap.parse_args()
    cfg = C.load_config()
    if a.cmd == "show":
        show(cfg)
    elif a.cmd == "set-max":
        if a.n is None:
            sys.exit("用法：fleet.py set-max 4")
        set_max(cfg, a.market or cfg.get("fleet_market", "spot"), a.n)
        show(cfg)
    else:
        for mk in C.fleet_ids(cfg):
            set_max(cfg, mk, 0)
        show(cfg)
        print("所有上限都是 0。到 EC2 Console（或 Deadline Cloud monitor）確認機器數 = 0。")


if __name__ == "__main__":
    main()
