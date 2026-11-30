"""Shared helpers: config, AWS clients, job submission, monitoring, metrics."""
import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
BUNDLE = ROOT / "job_bundle"
CONFIG = ROOT / "config.json"

SUMMARY_FIELDS = [
    "label", "exp", "operator", "datetime", "job_id", "status", "workers", "chunk", "market", "frames",
    "samples", "first_task_latency_sec", "render_sec", "total_sec", "avg_task_sec", "p90_task_sec",
    "worker_hours", "instance_hours", "est_cost_usd", "utilization", "peak_active", "retries", "failed_tasks",
    "change_at_sec", "change_to", "response_sec", "notes",
]


def load_config():
    if not CONFIG.exists():
        sys.exit("找不到 config.json。請先執行：Copy-Item config.example.json config.json")
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    return cfg


def session(cfg):
    import boto3
    return boto3.Session(profile_name=cfg["profile"], region_name=cfg["region"])


def deadline(cfg):
    return session(cfg).client("deadline")


def log(msg):
    RESULTS.mkdir(exist_ok=True)
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(RESULTS / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def paginate(fn, key, **kw):
    out, token = [], None
    while True:
        r = fn(**kw, **({"nextToken": token} if token else {}))
        out += r.get(key, [])
        token = r.get("nextToken")
        if not token:
            return out


def fleet_ids(cfg):
    ids = {"spot": cfg.get("fleet_id")}
    if cfg.get("fleet_id_ondemand"):
        ids["on-demand"] = cfg["fleet_id_ondemand"]
    return {k: v for k, v in ids.items() if v}


def asg_for(cfg, market):
    """Customer-managed mode: the EC2 Auto Scaling group that provides workers for this market."""
    return cfg.get("asg_name_ondemand") if market == "on-demand" else cfg.get("asg_name")


def asg_mode(cfg):
    return bool(cfg.get("asg_name"))


def asg_count(cfg, market):
    name = asg_for(cfg, market)
    if not name:
        return 0
    g = session(cfg).client("autoscaling").describe_auto_scaling_groups(
        AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
    return sum(1 for i in g["Instances"] if not i["LifecycleState"].startswith("Terminat"))


def set_desired(cfg, market, n):
    name = asg_for(cfg, market)
    if not name:
        raise SystemExit(f"config.json 沒有 {market} 的 asg_name")
    asc = session(cfg).client("autoscaling")
    g = asc.describe_auto_scaling_groups(AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
    if n > g["MaxSize"]:
        asc.update_auto_scaling_group(AutoScalingGroupName=name, MaxSize=n)
    asc.set_desired_capacity(AutoScalingGroupName=name, DesiredCapacity=n, HonorCooldown=False)
    log(f"  ASG {market}（{name}）desired = {n}")


def scale_down_idle(cfg, client, job_id, market, fleet_id, target):
    """Gracefully shrink to `target` instances: only terminate instances whose worker has no open
    session (finished its current task), never one that is rendering. Returns instances left."""
    name = asg_for(cfg, market)
    asc = session(cfg).client("autoscaling")
    g = asc.describe_auto_scaling_groups(AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
    live = [i["InstanceId"] for i in g["Instances"] if not i["LifecycleState"].startswith("Terminat")]
    extra = len(live) - target
    if extra <= 0:
        return len(live)
    busy_workers = {x["workerId"] for x in sessions_of(client, cfg, job_id) if not x.get("endedAt")}
    inst_of = {}
    for w in paginate(client.list_workers, "workers", farmId=cfg["farm_id"], fleetId=fleet_id):
        arn = (w.get("hostProperties") or {}).get("ec2InstanceArn", "")
        if arn:
            inst_of[arn.split("/")[-1]] = w["workerId"]
    # instances still booting (no worker yet) go first, then idle workers; busy ones are kept
    idle = [i for i in live if i not in inst_of] + [i for i in live if i in inst_of and inst_of[i] not in busy_workers]
    for iid in idle[:extra]:
        asc.terminate_instance_in_auto_scaling_group(InstanceId=iid, ShouldDecrementDesiredCapacity=True)
        log(f"  -> 關掉閒置的 worker {iid}")
    return len(live) - min(extra, len(idle))


def worker_count(cfg, client, market, fleet_id):
    if asg_mode(cfg):
        return asg_count(cfg, market)
    return client.get_fleet(farmId=cfg["farm_id"], fleetId=fleet_id).get("workerCount", 0)


def price(cfg, market):
    return float(cfg.get("price_per_worker_hour", {}).get(market, 0) or 0)


# ---------------------------------------------------------------- submission

def submit_job(cfg, label, chunk, max_workers, frame_start=None, frame_end=None):
    """Submit the job bundle with job attachments; returns job id."""
    from deadline.client import api
    from deadline.client.config import config_file

    dc = config_file.read_config()
    config_file.set_setting("defaults.aws_profile_name", cfg["profile"], dc)
    config_file.set_setting("defaults.farm_id", cfg["farm_id"], dc)
    config_file.set_setting("defaults.queue_id", cfg["queue_id"], dc)
    config_file.set_setting("settings.auto_accept", "true", dc)

    out_dir = ROOT / "renders" / label
    out_dir.mkdir(parents=True, exist_ok=True)
    params = [
        {"name": "JobName", "value": label},
        {"name": "SceneFile", "value": str(Path(cfg["scene_file"]).resolve())},
        {"name": "OutputDir", "value": str(out_dir)},
        {"name": "FrameStart", "value": str(frame_start or cfg["frame_start"])},
        {"name": "FrameEnd", "value": str(frame_end or cfg["frame_end"])},
        {"name": "ChunkSize", "value": str(chunk)},
        {"name": "Samples", "value": str(cfg["samples"])},
        {"name": "CondaPackages", "value": cfg["conda_packages"]},
        {"name": "CondaChannels", "value": cfg["conda_channels"]},
    ]
    job_id = api.create_job_from_job_bundle(
        str(BUNDLE), params, name=label, config=dc,
        max_worker_count=max_workers,
        max_retries_per_task=cfg.get("max_retries_per_task", 2),
        max_failed_tasks_count=cfg.get("max_failed_tasks", 10),
        require_paths_exist=True,
        interactive_confirmation_callback=lambda msg, default: True,
        print_function_callback=lambda s: None,
    )
    if not job_id:
        raise RuntimeError("job 沒有送出成功（create_job_from_job_bundle 沒有回傳 job id）")
    return job_id


def wait_cold(cfg, client, fleets):
    """Wait until every fleet used has 0 workers, so each run starts cold."""
    t0 = time.time()
    while True:
        counts = {m: worker_count(cfg, client, m, f) for m, f in fleets.items()}
        if all(c == 0 for c in counts.values()):
            return
        if time.time() - t0 > cfg.get("cold_start_timeout_sec", 1800):
            log(f"  ! 等了 {int(time.time() - t0)} 秒 fleet 還沒縮到 0（{counts}），直接送出，備註會記錄")
            return
        if asg_mode(cfg):
            for m in fleets:
                if counts[m]:
                    set_desired(cfg, m, 0)
        log(f"  等待 worker 縮到 0 台（冷啟動）：{counts}")
        time.sleep(30)


# ---------------------------------------------------------------- monitoring

def iso(dt):
    return dt.astimezone(timezone.utc).isoformat() if dt else ""


def job_ids(cfg, job_id):
    return dict(farmId=cfg["farm_id"], queueId=cfg["queue_id"], jobId=job_id)


def tasks_of(client, cfg, job_id):
    ids = job_ids(cfg, job_id)
    tasks = []
    for st in paginate(client.list_steps, "steps", **ids):
        tasks += paginate(client.list_tasks, "tasks", stepId=st["stepId"], **ids)
    return tasks


def sessions_of(client, cfg, job_id):
    return paginate(client.list_sessions, "sessions", **job_ids(cfg, job_id))


TERMINAL = {"SUCCEEDED", "FAILED", "CANCELED", "SUSPENDED"}


def monitor(cfg, job_id, label, exp, fleets, change=None, market=None):
    """Poll every poll_sec. change = (after_sec_from_first_task, new_max). Returns change info."""
    client = deadline(cfg)
    ts_dir = RESULTS / exp
    ts_dir.mkdir(parents=True, exist_ok=True)
    ts_path = ts_dir / f"{label}.csv"
    new_file = not ts_path.exists()
    f = open(ts_path, "a", newline="", encoding="utf-8")
    w = csv.writer(f)
    if new_file:
        w.writerow(["time_utc", "elapsed_sec", "status", "done", "total", "max", "active", "fleet"])
    t0 = None
    first_start = None
    changed_at = None
    shrink_to = None
    try:
        while True:
            j = client.get_job(**job_ids(cfg, job_id))
            t0 = t0 or j["createdAt"]
            counts = j.get("taskRunStatusCounts", {})
            total = sum(counts.values())
            done = counts.get("SUCCEEDED", 0)
            sess = sessions_of(client, cfg, job_id)
            active = sum(1 for s in sess if not s.get("endedAt"))
            fleet_n = sum(worker_count(cfg, client, m, fid) for m, fid in fleets.items())
            now = datetime.now(timezone.utc)
            elapsed = int((now - t0).total_seconds())
            status = j.get("taskRunStatus", "?")
            w.writerow([now.isoformat(), elapsed, status, done, total, j.get("maxWorkerCount"), active, fleet_n])
            f.flush()
            print(f"  {elapsed:5d}s {status:<10} done={done}/{total} max={j.get('maxWorkerCount')} "
                  f"active={active} fleet={fleet_n}", flush=True)
            if first_start is None and j.get("startedAt"):
                first_start = j["startedAt"]
            if change and changed_at is None and first_start is not None:
                after, new_max = change
                if (now - first_start).total_seconds() >= after:
                    client.update_job(maxWorkerCount=new_max, **job_ids(cfg, job_id))
                    mk = market or cfg.get("fleet_market", "spot")
                    if asg_mode(cfg):
                        if new_max >= (j.get("maxWorkerCount") or 0):
                            set_desired(cfg, mk, new_max)       # scale up right away
                        else:
                            shrink_to = new_max                 # scale down only idle workers
                    changed_at = now
                    log(f"  -> [{label}] 執行中把 max 改成 {new_max}（第一個 task 開始後 {after} 秒）")
            if shrink_to is not None and status not in TERMINAL:
                mk = market or cfg.get("fleet_market", "spot")
                left = scale_down_idle(cfg, client, job_id, mk, fleets[mk], shrink_to)
                if left <= shrink_to:
                    shrink_to = None
            if status in TERMINAL and j.get("endedAt"):
                return {"changed_at": changed_at, "change_to": change[1] if change and changed_at else None}
            time.sleep(cfg.get("poll_sec", 15))
    finally:
        f.close()


# ---------------------------------------------------------------- metrics

def peak_overlap(intervals):
    ev = []
    for s, e in intervals:
        ev += [(s, 1), (e, -1)]
    cur = best = 0
    for _, d in sorted(ev, key=lambda x: (x[0], x[1])):
        cur += d
        best = max(best, cur)
    return best


def active_at(intervals, t):
    return sum(1 for s, e in intervals if s <= t < e)


def response_time(intervals, changed_at, target, scale_up):
    """Seconds after changed_at until active workers reach target (>= when up, <= when down)."""
    if not changed_at:
        return ""
    points = sorted({changed_at} | {s for s, _ in intervals if s >= changed_at}
                    | {e for _, e in intervals if e >= changed_at})
    for t in points:
        n = active_at(intervals, t)
        if (scale_up and n >= target) or (not scale_up and n <= target):
            return round((t - changed_at).total_seconds(), 1)
    return "not reached"


def summarize(cfg, job_id, label, exp, workers, chunk, market, change_info=None, notes="", scaled_at=None):
    client = deadline(cfg)
    j = client.get_job(**job_ids(cfg, job_id))
    tasks = tasks_of(client, cfg, job_id)
    sess = sessions_of(client, cfg, job_id)
    now = datetime.now(timezone.utc)
    created, ended = j["createdAt"], j.get("endedAt") or now

    t_iv = [(t["startedAt"], t["endedAt"]) for t in tasks if t.get("startedAt") and t.get("endedAt")]
    durs = sorted((e - s).total_seconds() for s, e in t_iv)
    s_iv = [(s["startedAt"], s.get("endedAt") or ended) for s in sess if s.get("startedAt")]
    worker_sec = sum((e - s).total_seconds() for s, e in s_iv)
    first = min((s for s, _ in t_iv), default=None)
    last = max((e for _, e in t_iv), default=None)
    p90 = durs[min(len(durs) - 1, math.ceil(0.9 * len(durs)) - 1)] if durs else 0
    wh = worker_sec / 3600
    ci = change_info or {}
    # Instance-hours actually paid for (customer-managed): from scale-up until the job ends.
    inst_h = ""
    if scaled_at:
        if ci.get("changed_at"):
            inst_sec = workers * (ci["changed_at"] - scaled_at).total_seconds() + \
                ci["change_to"] * (ended - ci["changed_at"]).total_seconds()
        else:
            inst_sec = workers * (ended - scaled_at).total_seconds()
        inst_h = round(inst_sec / 3600, 4)
    resp = ""
    if ci.get("changed_at"):
        resp = response_time(s_iv, ci["changed_at"], ci["change_to"], scale_up=ci["change_to"] > workers)

    row = {
        "label": label, "exp": exp, "operator": cfg.get("operator", ""),
        "datetime": created.astimezone().strftime("%Y-%m-%d %H:%M"), "job_id": job_id,
        "status": j.get("taskRunStatus"), "workers": workers, "chunk": chunk, "market": market,
        "frames": f"{cfg['frame_start']}-{cfg['frame_end']}" if exp != "smoke" else "1-10",
        "samples": cfg["samples"],
        "first_task_latency_sec": round((first - created).total_seconds(), 1) if first else "",
        "render_sec": round((last - first).total_seconds(), 1) if first and last else "",
        "total_sec": round((ended - created).total_seconds(), 1),
        "avg_task_sec": round(sum(durs) / len(durs), 1) if durs else "",
        "p90_task_sec": round(p90, 1),
        "worker_hours": round(wh, 4),
        "instance_hours": inst_h,
        "est_cost_usd": round((inst_h if inst_h != "" else wh) * price(cfg, market), 4),
        "utilization": round(sum(durs) / worker_sec, 3) if worker_sec else "",
        "peak_active": peak_overlap(s_iv),
        "retries": sum(t.get("failureRetryCount", 0) or 0 for t in tasks),
        "failed_tasks": sum(1 for t in tasks if t.get("runStatus") == "FAILED"),
        "change_at_sec": round((ci["changed_at"] - first).total_seconds(), 1) if ci.get("changed_at") and first else "",
        "change_to": ci.get("change_to") or "",
        "response_sec": resp,
        "notes": notes,
    }
    # 配額剛好 8 vCPU：開不到預定台數時 ASG 不會報錯，只能從實際同時在跑的 worker 數看出來
    expected = max(workers, ci.get("change_to") or 0)
    short = row["peak_active"] < expected
    if short:
        row["notes"] = "; ".join(x for x in (notes, f"peak_active {row['peak_active']} < {expected}") if x)
    path = RESULTS / f"{exp}_summary.csv"
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    print("\n================ 請把以下數字填進實驗紀錄表 ================")
    for k in SUMMARY_FIELDS:
        if row[k] != "":
            print(f"  {k:<24} {row[k]}")
    print("============================================================")
    if short:
        print(f"  ! 最多只有 {row['peak_active']} 台同時在跑，少於預定的 {expected} 台（配額或 Spot 容量不足？）。"
              "這筆數據已在 notes 標註，建議重跑")
    if price(cfg, market) == 0:
        print("  ! config.json 的 price_per_worker_hour 是 0，所以 est_cost_usd 也是 0")
    print("  提醒：費用是估計值（customer-managed 用 instance_hours，否則用 worker_hours），真正費用以 Billing 為準。\n")
    log(f"[{label}] {row['status']} total={row['total_sec']}s worker_hours={row['worker_hours']} "
        f"cost=${row['est_cost_usd']}")
    return row


def run_one(cfg, exp, label, workers, chunk=1, market=None, change=None, frames=None,
            cold=True, dry_run=False):
    market = market or cfg.get("fleet_market", "spot")
    fleets = fleet_ids(cfg)
    if dry_run:
        print(f"  [dry-run] {label}: workers={workers} chunk={chunk} market={market} change={change}")
        return None
    client = deadline(cfg)
    notes = []
    if cold:
        wait_cold(cfg, client, fleets)
        counts = {m: client.get_fleet(farmId=cfg["farm_id"], fleetId=f).get("workerCount", 0)
                  for m, f in fleets.items()}
        if any(counts.values()):
            notes.append(f"not cold: {counts}")
    fs, fe = frames or (None, None)
    scaled_at = None
    try:
        if asg_mode(cfg):
            set_desired(cfg, market, workers)
            scaled_at = datetime.now(timezone.utc)
        job_id = submit_job(cfg, label, chunk, workers, fs, fe)
        log(f"[{label}] 送出 job {job_id}（workers={workers} chunk={chunk} market={market}）")
        print(f"  Ctrl+C 會停止監控並把 ASG 設回 0，job 不會被取消。接回來：python experiments/run.py watch --exp {exp} "
              f"--label {label} --job-id {job_id} --workers {workers} --chunk {chunk} --market {market}")
        info = monitor(cfg, job_id, label, exp, fleets, change, market)
    finally:
        if asg_mode(cfg):
            set_desired(cfg, market, 0)   # stop paying when the job is over, on Ctrl+C, or if submit fails
    return summarize(cfg, job_id, label, exp, workers, chunk, market, info, "; ".join(notes), scaled_at)
