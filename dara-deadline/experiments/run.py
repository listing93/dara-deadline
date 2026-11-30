#!/usr/bin/env python3
"""DARA experiments on AWS Deadline Cloud.

  python experiments/run.py check                       # 檢查設定（不花錢）
  python experiments/run.py estimate                    # 估算每個實驗的時間與費用（不花錢）
  python experiments/run.py smoke                       # 10 格、1 台 worker
  python experiments/run.py exp01 --workers 1 2 4 --repeat 1
  python experiments/run.py exp02 --chunk 1 5 10 --workers 4 --repeat 1
  python experiments/run.py exp03 --market spot on-demand --workers 4 --repeat 1
  python experiments/run.py exp04 --scenario up down --repeat 1
  python experiments/run.py watch --exp exp01 --label exp01_w4_r1 --job-id job-xxxx --workers 4
加上 --dry-run 只印出計畫和估算，不送 job。
--repeat N 是「第 N 輪」（標籤 _rN），不是跑 N 次。建議第 1 輪全部跑完再跑第 2 輪。
"""
import argparse
import csv
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

EXP04 = {"up": (1, 4, 420), "down": (4, 1, 300)}  # start max, new max, seconds after first task
MAX_WORKERS = 4  # EC2 vCPU quota 8 per market = 4 x c6a.large (2 vCPU)


def sec_per_frame(cfg):
    path = C.RESULTS / "smoke_summary.csv"
    if path.exists():
        rows = [r for r in csv.DictReader(open(path, encoding="utf-8"))
                if r.get("status") == "SUCCEEDED" and r.get("avg_task_sec")]
        if rows:
            return float(rows[-1]["avg_task_sec"]), "最近一次 smoke"
    return 20.0, "預設值（還沒跑 smoke）"


def estimate_one(cfg, workers, chunk, market):
    spf, _ = sec_per_frame(cfg)
    frames = cfg["frame_end"] - cfg["frame_start"] + 1
    tasks = math.ceil(frames / chunk)
    render = math.ceil(tasks / workers) * min(chunk, frames) * spf
    startup = cfg.get("est_startup_sec", 360)
    total = startup + render
    cost = workers * (startup + render) / 3600 * C.price(cfg, market)
    return total, cost


def print_plan(cfg, plan):
    tot_t = tot_c = 0
    for label, workers, chunk, market, _ in plan:
        t, c = estimate_one(cfg, workers, chunk, market)
        tot_t += t + 120
        tot_c += c
        print(f"  {label:<22} workers={workers} chunk={chunk:<2} {market:<9} 約 {t / 60:5.1f} 分鐘  約 ${c:.3f}")
    spf, src = sec_per_frame(cfg)
    print(f"  合計約 {tot_t / 60:.0f} 分鐘（含冷啟動等待），費用上限約 ${tot_c:.2f}"
          f"（每格 {spf:.1f} 秒，來源：{src}）")
    if C.price(cfg, plan[0][3] if plan else "spot") == 0:
        print("  ! price_per_worker_hour 還沒填，費用會顯示 0")


def build_plan(cfg, a):
    m = cfg.get("fleet_market", "spot")
    r = a.repeat
    if a.cmd == "smoke":
        return [(f"smoke_r{r}", 1, 1, m, None)]
    if a.cmd == "exp01":
        return [(f"exp01_w{w}_r{r}", w, 1, m, None) for w in a.workers]
    if a.cmd == "exp02":
        w = a.workers[0]
        return [(f"exp02_c{c}_r{r}", w, c, m, None) for c in a.chunk]
    if a.cmd == "exp03":
        w = a.workers[0]
        return [(f"exp03_{mk.replace('-', '')}_r{r}", w, 1, mk, None) for mk in a.market]
    if a.cmd == "exp04":
        return [(f"exp04_{s}_r{r}", EXP04[s][0], 1, m, (EXP04[s][2], EXP04[s][1])) for s in a.scenario]
    raise SystemExit(a.cmd)


# ------------------------------------------------------------------- check

def check(cfg):
    ok = True

    def mark(good, msg, hint=""):
        nonlocal ok
        ok &= bool(good)
        print(("  ✓ " if good else "  ✗ ") + msg + ("" if good or not hint else f"\n      → {hint}"))

    for mod in ("boto3", "deadline", "yaml"):
        try:
            __import__(mod)
            mark(True, f"Python 套件 {mod}")
        except ImportError:
            mark(False, f"Python 套件 {mod}", "pip install -r requirements.txt")
    for k in ("region", "profile", "farm_id", "queue_id", "fleet_id", "scene_file"):
        mark(bool(cfg.get(k)), f"config.json: {k} = {cfg.get(k) or '(空白)'}")
    scene = Path(cfg.get("scene_file") or "")
    mark(scene.is_file(), f"場景檔存在：{scene}", "先跑 1.5 產生 scenes/dara_test.blend，並填完整路徑")
    for mk in ("spot", "on-demand"):
        p = C.price(cfg, mk)
        print(("  ✓ " if p else "  ! ") + f"單價 {mk} = ${p}/worker-hour" + ("" if p else "（沒填的話費用會算成 0）"))
    if cfg.get("conda_packages", "").strip() == "blender":
        print("  ! conda_packages 還沒固定版本（smoke 之後改成例如 blender=5.2）")
    try:
        s = C.session(cfg)
        ident = s.client("sts").get_caller_identity()
        mark(True, f"AWS 登入：帳號 {ident['Account']}")
    except Exception as e:  # noqa: BLE001
        mark(False, f"AWS 登入失敗：{type(e).__name__}", f"aws sso login --profile {cfg.get('profile')}")
        return ok
    if not (cfg.get("farm_id") and cfg.get("queue_id")):
        print("  ! farm_id / queue_id 還沒填，略過 Deadline Cloud 檢查")
        print("\n有 ✗，請先修正（見手冊第 11 節）。")
        return False
    d = s.client("deadline")
    try:
        farm = d.get_farm(farmId=cfg["farm_id"])
        mark(True, f"Farm {farm['displayName']}")
        q = d.get_queue(farmId=cfg["farm_id"], queueId=cfg["queue_id"])
        mark(q.get("status") in ("IDLE", "SCHEDULING", "SCHEDULING_BLOCKED"),
             f"Queue {q['displayName']} 狀態 {q.get('status')}")
        mark(bool(q.get("jobAttachmentSettings")), "Queue 有設定 job attachments bucket")
        mark(bool(q.get("roleArn")), "Queue 有 service role")
        envs = C.paginate(d.list_queue_environments, "environments", farmId=cfg["farm_id"], queueId=cfg["queue_id"])
        mark(bool(envs), f"Queue environment（conda）：{', '.join(e['name'] for e in envs) or '沒有'}",
             "Queue → Queue environments → 建立預設的 conda 環境")
        for mk, fid in C.fleet_ids(cfg).items():
            fl = d.get_fleet(farmId=cfg["farm_id"], fleetId=fid)
            mark(fl.get("status") == "ACTIVE", f"Fleet {fl['displayName']}（{mk}）狀態 {fl.get('status')}",
                 fl.get("statusMessage", ""))
            if C.asg_mode(cfg):
                asg = C.asg_for(cfg, mk)
                mx = 0
                try:
                    g = s.client("autoscaling").describe_auto_scaling_groups(
                        AutoScalingGroupNames=[asg])["AutoScalingGroups"][0]
                    mark(True, f"ASG {asg}：desired {g['DesiredCapacity']}、max {g['MaxSize']}")
                    mx = MAX_WORKERS if g["MaxSize"] == 0 else g["MaxSize"]  # 收工時是 0，送 job 會自動調回
                except Exception as e:  # noqa: BLE001
                    mark(False, f"讀取 ASG {asg} 失敗：{e}")
            else:
                mx = fl.get("maxWorkerCount", 0)
            print(("  ✓ " if mx >= MAX_WORKERS else "  ! ") + f"Fleet max = {mx}、min = {fl.get('minWorkerCount')}"
                  + ("" if mx >= MAX_WORKERS else
                     f"（EXP01 要 {MAX_WORKERS}：python experiments/fleet.py set-max {MAX_WORKERS}）"))
            assoc = d.list_queue_fleet_associations(farmId=cfg["farm_id"], queueId=cfg["queue_id"], fleetId=fid)
            st = [x["status"] for x in assoc.get("queueFleetAssociations", [])]
            mark("ACTIVE" in st, f"Fleet 與 Queue 已連結（{st or '沒有連結'}）",
                 "Fleet → Queue associations → Associate queues")
    except Exception as e:  # noqa: BLE001
        mark(False, f"讀取 Deadline Cloud 失敗：{e}")
    print("\n全部 ✓ 才繼續。" if ok else "\n有 ✗，請先修正（見手冊第 11 節）。")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "estimate", "smoke", "exp01", "exp02", "exp03", "exp04", "watch"])
    ap.add_argument("--workers", type=int, nargs="+", default=None)
    ap.add_argument("--chunk", type=int, nargs="+", default=[1, 5, 10])
    ap.add_argument("--market", nargs="+", default=["spot", "on-demand"], choices=["spot", "on-demand"])
    ap.add_argument("--scenario", nargs="+", default=["up", "down"], choices=list(EXP04))
    ap.add_argument("--repeat", type=int, default=1, help="第幾輪（標籤 _rN）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-cold", action="store_true", help="不等 fleet 縮到 0（不建議）")
    ap.add_argument("--exp")
    ap.add_argument("--label")
    ap.add_argument("--job-id")
    ap.add_argument("--market-one", dest="market_one", default=None)
    a = ap.parse_args()
    cfg = C.load_config()

    if a.cmd == "check":
        sys.exit(0 if check(cfg) else 1)

    if a.cmd == "estimate":
        m = cfg.get("fleet_market", "spot")
        print("EXP01（chunk 1）：")
        print_plan(cfg, [(f"exp01_w{w}", w, 1, m, None) for w in (1, 2, 4)])
        print("EXP02（4 台）：")
        print_plan(cfg, [(f"exp02_c{c}", 4, c, m, None) for c in (1, 5, 10)])
        print("EXP03（4 台）：")
        print_plan(cfg, [(f"exp03_{mk}", 4, 1, mk, None) for mk in ("spot", "on-demand")])
        print("EXP04：")
        print_plan(cfg, [(f"exp04_{s}", max(EXP04[s][:2]), 1, m, None) for s in EXP04])
        return

    if a.cmd == "watch":
        if not (a.exp and a.label and a.job_id):
            sys.exit("watch 需要 --exp --label --job-id")
        w = (a.workers or [1])[0]
        mk = a.market_one or (a.market[0] if len(a.market) == 1 else cfg.get("fleet_market", "spot"))
        info = C.monitor(cfg, a.job_id, a.label, a.exp, C.fleet_ids(cfg), market=mk)
        C.summarize(cfg, a.job_id, a.label, a.exp, w, a.chunk[0], mk, info, "reattached with watch")
        return

    if a.workers is None:
        a.workers = {"exp01": [1, 2, 4]}.get(a.cmd, [4])
    if a.cmd == "exp03" and "on-demand" in a.market and not cfg.get("fleet_id_ondemand"):
        sys.exit("EXP03 要先在 config.json 填 fleet_id_ondemand")

    plan = build_plan(cfg, a)
    print(f"{a.cmd}：{len(plan)} 個 job")
    print_plan(cfg, plan)
    if a.dry_run:
        return

    for label, workers, chunk, market, change in plan:
        if a.cmd == "exp03" and not C.asg_mode(cfg):
            import fleet as F
            F.use_only(cfg, market, workers)
        frames = (1, 10) if a.cmd == "smoke" else None
        C.run_one(cfg, a.cmd, label, workers, chunk, market, change, frames, cold=not a.no_cold)
    if a.cmd == "exp03":
        print("EXP03 結束。fleet 上限目前是最後一次的設定，做完當天記得：python experiments/fleet.py zero")
    print("完成。每天收工前：python experiments/fleet.py zero")


if __name__ == "__main__":
    main()
