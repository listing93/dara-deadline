"""DARA 實驗執行器：送出 job → 每 15 秒記錄狀態 → 跑完寫入摘要 CSV。

常用指令（在專案根目錄執行）：
  python experiments/run.py check                         # 檢查設定與權限
  python experiments/run.py estimate --workers 1 2 4      # 用模型估算時間與費用（不花錢）
  python experiments/run.py smoke                          # 平台測試：10 格、1 台
  python experiments/run.py exp01 --workers 4 --repeat 1
  python experiments/run.py exp02 --chunk 5 --workers 4 --repeat 1
  python experiments/run.py exp03 --market on-demand --workers 4 --repeat 1
  python experiments/run.py exp04 --from 1 --to 4 --repeat 1
  python experiments/run.py exp05 --class tight --method dara --deadline-min 25 --budget 2 --repeat 1
  python experiments/run.py watch --exp exp01 --label exp01_w4_r1 --job-id job-xxx   # 中斷後接回監控

每個實驗指令都可以加 --dry-run：只印出估算和要執行的指令，不送出 job。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.config import load_config, price_per_worker_hour  # noqa: E402
from common.deadline_utils import Deadline  # noqa: E402
from dara import dara_core  # noqa: E402

BUNDLE = ROOT / "bundles" / "blender_render"
CMF_BUNDLE = ROOT / "dara-deadline" / "job_bundle"  # 朋友 CMF 版的 job bundle（EXP01~04 用的同一套）
RESULTS = ROOT / "results"
POLL_SEC = 15


# ---------------------------------------------------------------- 工具
def now_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time()).strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"[{now_iso()}] {msg}"
    print(line, flush=True)
    RESULTS.mkdir(exist_ok=True)
    with open(RESULTS / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_model() -> dict:
    p = ROOT / "dara" / "model.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def model_with_price(cfg: dict, market: str | None = None) -> dict:
    m = load_model()
    price = price_per_worker_hour(cfg, market)
    if price > 0:
        m["price_per_worker_hour"] = price
    return m


def n_tasks(cfg: dict, chunk: int) -> int:
    frames = int(cfg["frame_end"]) - int(cfg["frame_start"]) + 1
    return (frames + chunk - 1) // chunk


def append_summary(exp: str, row: dict) -> Path:
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{exp}_summary.csv"
    exists = path.exists()
    if exists:
        with open(path, encoding="utf-8-sig") as f:
            header = next(csv.reader(f), [])
        fields = header + [k for k in row if k not in header]
        if fields != header:  # 有新欄位就整個重寫
            with open(path, encoding="utf-8-sig") as f:
                old = list(csv.DictReader(f))
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(old)
    else:
        fields = list(row)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if not exists:
            w.writeheader()
        w.writerow(row)
    return path


# ---------------------------------------------------------------- Runner
class Runner:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._dl = None
        self.market = cfg.get("fleet_market", "spot")

    @property
    def dl(self) -> Deadline:  # 需要時才連 AWS（estimate / dry-run 不需要登入）
        if self._dl is None:
            c = self.cfg
            self._dl = Deadline(c["farm_id"], c["queue_id"], c.get("region"), c.get("profile"))
        return self._dl

    # ----- fleet -----
    def active_fleet(self) -> str:
        if self.market == "on-demand" and self.cfg.get("fleet_id_ondemand"):
            return self.cfg["fleet_id_ondemand"]
        return self.cfg["fleet_id"]

    def use_market(self, market: str) -> None:
        """EXP03：只讓指定的 fleet 接工作。"""
        od = self.cfg.get("fleet_id_ondemand")
        if not od:
            raise SystemExit("config.json 沒有 fleet_id_ondemand，請先建立 On-Demand fleet（見實驗指南 EXP03）")
        self.dl.set_fleet_association(self.cfg["fleet_id"], market in ("spot", "both"))
        self.dl.set_fleet_association(od, market in ("on-demand", "both"))
        self.market = market if market != "both" else "spot"
        log(f"fleet 切換：{market}")

    # ----- CMF（customer-managed fleet）-----
    @property
    def cmf(self) -> bool:
        return bool(self.cfg.get("asg_name"))

    def asg(self):
        from common.asg import Asg
        return Asg(self.cfg["asg_name"], self.cfg.get("region"), self.cfg.get("profile"))

    def asg_live(self) -> int:
        g = self.asg().group()
        return sum(1 for i in g["Instances"] if not i["LifecycleState"].startswith(("Terminat", "Detach")))

    def wait_cold(self, timeout_min: int = 30) -> None:
        """等 fleet 的 worker 全部關掉，讓每次實驗都從冷啟動開始，結果才公平。"""
        fleets = [self.cfg["fleet_id"]] + ([self.cfg["fleet_id_ondemand"]] if self.cfg.get("fleet_id_ondemand") else [])
        t0 = time.time()
        while True:
            # CMF 看 ASG 還有幾台機器；service-managed fleet 看 Deadline 的 worker
            busy = self.asg_live() if self.cmf else sum(self.dl.fleet_busy_count(f) for f in fleets)
            if busy == 0:
                log("fleet 已經沒有 worker，開始實驗（冷啟動）")
                return
            if time.time() - t0 > timeout_min * 60:
                log(f"等了 {timeout_min} 分鐘 fleet 仍有 {busy} 台 worker，直接開始（請在紀錄表備註）")
                return
            log(f"等待 fleet 縮到 0 台（目前 {busy} 台）...")
            time.sleep(30)

    # ----- submit -----
    def submit(self, label: str, max_workers: int, chunk: int, extra: dict | None = None,
               dry_run: bool = False) -> str | None:
        cfg = self.cfg
        out_dir = ROOT / "renders" / label
        scene = str(Path(cfg["scene_file"]).resolve())
        if self.cmf:
            # CMF：用朋友 EXP01~04 的 bundle 和參數，EXP05 才能和模型、EXP01 的數字比較
            bundle = CMF_BUNDLE
            params = {
                "JobName": f"DARA {label}", "SceneFile": scene, "OutputDir": str(out_dir),
                "FrameStart": cfg["frame_start"], "FrameEnd": cfg["frame_end"],
                "ChunkSize": chunk, "Samples": cfg.get("samples", 32),
                "CondaPackages": cfg.get("conda_packages", ""),  # Blender 已裝在機器上，留空
                "CondaChannels": cfg.get("conda_channels", "deadline-cloud"),
            }
        else:
            bundle = BUNDLE
            params = {
                "BlendFile": scene,
                "OutputDir": str(out_dir),
                "FrameStart": cfg["frame_start"], "FrameEnd": cfg["frame_end"],
                "ChunkSize": chunk, "Samples": cfg.get("samples", 32),
                "ResX": cfg.get("res_x", 640), "ResY": cfg.get("res_y", 360),
                "RunLabel": label, "MakeVideo": "false",
                "CondaPackages": cfg.get("conda_packages", "blender"),
            }
        params.update(extra or {})
        exe = shutil.which("deadline")
        if not exe and not dry_run:
            raise SystemExit("找不到 deadline 指令，請先 pip install \"deadline[gui]\"")
        exe = exe or "deadline"
        cmd = [exe, "bundle", "submit", str(bundle), "--yes",
               "--farm-id", cfg["farm_id"], "--queue-id", cfg["queue_id"],
               "--name", f"DARA {label}", "--max-worker-count", str(max_workers)]
        if cfg.get("region"):
            cmd += ["--region", cfg["region"]]
        if cfg.get("profile"):
            cmd += ["--profile", cfg["profile"]]
        for k, v in params.items():
            cmd += ["-p", f"{k}={v}"]
        if dry_run:
            print("（dry-run）將執行：\n  " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
            return None
        if not Path(scene).exists():
            raise SystemExit(f"找不到場景檔 {scene}（config.json 的 scene_file）")
        out_dir.mkdir(parents=True, exist_ok=True)
        log(f"送出 {label}（max workers={max_workers}, chunk={chunk}）")
        # deadline CLI 有些步驟不看 --profile，只看 AWS_PROFILE；沒設的話會去找 EC2 的憑證而卡住
        env = dict(os.environ)
        if cfg.get("profile"):
            env["AWS_PROFILE"] = cfg["profile"]
        if cfg.get("region"):
            env["AWS_DEFAULT_REGION"] = cfg["region"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=env, stdin=subprocess.DEVNULL, timeout=600)
        except subprocess.TimeoutExpired:
            raise SystemExit("送出超過 10 分鐘沒反應，請確認 AWS 登入（aws sts get-caller-identity --profile dara）")
        text = (p.stdout or "") + (p.stderr or "")
        ids = re.findall(r"job-[0-9a-f]{32}", text)
        if p.returncode != 0 or not ids:
            print(text)
            raise SystemExit("送出失敗，請看上面的訊息")
        log(f"job id = {ids[-1]}")
        return ids[-1]

    # ----- monitor -----
    def monitor(self, exp: str, label: str, job_id: str, on_tick=None) -> tuple[dict, list[dict]]:
        out = RESULTS / exp / f"{label}.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        rows, t0 = [], None
        fleet = self.active_fleet()
        log(f"開始監控 {job_id}，時間序列寫入 {out.relative_to(ROOT)}（Ctrl+C 可中斷，job 不會被取消）")
        with open(out, "w", newline="", encoding="utf-8-sig") as f:
            w = None
            while True:
                try:
                    snap = self.dl.snapshot(job_id)
                    fleet_busy = self.dl.fleet_busy_count(fleet)
                except Exception as e:  # 網路暫時失敗就下一輪再試
                    log(f"讀取狀態失敗（{e}），{POLL_SEC} 秒後重試")
                    time.sleep(POLL_SEC)
                    continue
                t0 = t0 or snap["created_at"] or snap["now"]
                r, s = snap["render"], snap["sessions"]
                row = {
                    "t_sec": round(snap["now"] - t0), "time": now_iso(snap["now"]),
                    "max_workers": snap["max_workers"], "active_workers": s["active"],
                    "fleet_workers": fleet_busy, "done": r["done"], "running": r["running"],
                    "remaining": r["remaining"], "failed": r["failed"], "total": r["total"],
                    "worker_sec": round(s["worker_sec"]), "status": snap["task_run_status"],
                }
                if on_tick:
                    extra = on_tick(snap, row) or {}
                    row.update(extra)
                if w is None:
                    names = list(row) + ([] if "event" in row else ["event"])
                    w = csv.DictWriter(f, fieldnames=names, extrasaction="ignore")
                    w.writeheader()
                w.writerow(row)
                f.flush()
                rows.append(row)
                print(f"  t={row['t_sec']:>5}s  max={row['max_workers']}  active={row['active_workers']}"
                      f"  fleet={fleet_busy}  done={r['done']}/{r['total']}  running={r['running']}"
                      f"  {row['status']}", flush=True)
                if snap["terminal"]:
                    log(f"job 結束：{snap['task_run_status']}")
                    return snap, rows
                time.sleep(POLL_SEC)

    # ----- summary -----
    def summarize(self, exp: str, label: str, snap: dict, rows: list[dict], **extra) -> dict:
        r, s = snap["render"], snap["sessions"]
        d = sorted(r["durations"])
        created = snap["created_at"]
        price = price_per_worker_hour(self.cfg, self.market)
        end = snap["ended_at"] or snap["now"]
        render_sec = (r["last_task_end"] - r["first_task_start"]) if r["first_task_start"] and r["last_task_end"] else None
        row = {
            "exp": exp, "label": label, "job_id": snap["job_id"], "status": snap["task_run_status"],
            "market": self.market, "chunk_size": snap["chunk_size"],
            "frames": int(snap["frame_end"]) - int(snap["frame_start"]) + 1,
            "tasks": r["total"], "submitted_at": now_iso(created),
            "first_task_latency_sec": round(r["first_task_start"] - created) if r["first_task_start"] else "",
            "render_sec": round(render_sec) if render_sec else "",
            "total_sec": round(end - created),
            "avg_task_sec": round(statistics.mean(d), 1) if d else "",
            "p90_task_sec": round(d[int(0.9 * (len(d) - 1))], 1) if d else "",
            "worker_sec": round(s["worker_sec"]),
            "worker_hours": round(s["worker_sec"] / 3600, 3),
            "price_per_worker_hour": price,
            "est_cost_usd": round(s["worker_sec"] / 3600 * price, 4),
            "utilization": round(sum(d) / s["worker_sec"], 3) if s["worker_sec"] and d else "",
            "peak_active": max((x["active_workers"] for x in rows), default=0),
            "sessions": s["count"], "failed_tasks": r["failed"], "retries": r["retries"],
        }
        row.update(extra)
        path = append_summary(exp, row)
        log(f"摘要已寫入 {path.relative_to(ROOT)}")
        print("\n===== 請把以下數字填進實驗紀錄表 =====")
        for k, v in row.items():
            print(f"  {k:<24}{v}")
        print("=====================================\n")
        return row


# ---------------------------------------------------------------- 各實驗
def run_fixed(rn: Runner, exp: str, label: str, workers: int, chunk: int, args, **extra) -> dict | None:
    est = dara_core.estimate(n_tasks(rn.cfg, chunk), chunk, workers, model_with_price(rn.cfg, rn.market))
    log(f"{label} 預估：{est['remaining_sec'] / 60:.1f} 分鐘，約 ${est['cost']:.3f}（模型版本：{load_model().get('version')}）")
    if not args.dry_run and not args.no_cold:
        rn.wait_cold()
    job = rn.submit(label, workers, chunk, dry_run=args.dry_run)
    if not job:
        return None
    snap, rows = rn.monitor(exp, label, job)
    return rn.summarize(exp, label, snap, rows, workers=workers, repeat=args.repeat,
                        predicted_sec=round(est["remaining_sec"]), **extra)


def cmd_smoke(rn: Runner, args):
    rn.cfg = dict(rn.cfg, frame_start=1, frame_end=10)
    run_fixed(rn, "smoke", f"smoke_{int(time.time())}", 1, 1, args)


def cmd_exp01(rn, args):
    for n in args.workers:
        run_fixed(rn, "exp01", f"exp01_w{n}_r{args.repeat}", n, args.chunk, args)


def cmd_exp02(rn, args):
    for c in args.chunk:
        run_fixed(rn, "exp02", f"exp02_c{c}_w{args.workers}_r{args.repeat}", args.workers, c, args)


def cmd_exp03(rn, args):
    if not args.dry_run:
        rn.use_market(args.market)
    else:
        rn.market = args.market if args.market != "both" else "spot"
    run_fixed(rn, "exp03", f"exp03_{args.market}_w{args.workers}_r{args.repeat}", args.workers, args.chunk, args)
    if not args.dry_run and args.market != "spot":
        rn.use_market("spot")  # 做完切回主要 fleet


def cmd_exp04(rn, args):
    label = f"exp04_{args.from_n}to{args.to_n}_r{args.repeat}"
    if args.dry_run:
        rn.submit(label, args.from_n, args.chunk, dry_run=True)
        return
    if not args.no_cold:
        rn.wait_cold()
    job = rn.submit(label, args.from_n, args.chunk)
    st = {"switch_ts": None, "reached_ts": None, "switch_done": None, "reached_done": None}

    def on_tick(snap, row):
        r = snap["render"]
        frac = r["done"] / r["total"] if r["total"] else 0
        ev = ""
        if st["switch_ts"] is None and frac >= args.switch_at:
            st["switch_ts"] = rn.dl.set_max_workers(job, args.to_n)
            st["switch_done"] = r["done"]
            ev = f"SWITCH {args.from_n}->{args.to_n}"
            log(f"進度 {frac:.0%}，把 worker 上限從 {args.from_n} 改成 {args.to_n}")
        elif st["switch_ts"] and st["reached_ts"] is None:
            a = snap["sessions"]["active"]
            if (args.to_n > args.from_n and a >= args.to_n) or (args.to_n < args.from_n and a <= args.to_n):
                st["reached_ts"], st["reached_done"] = snap["now"], r["done"]
                ev = "REACHED"
                log(f"實際 worker 數達到 {args.to_n}，恢復時間 {snap['now'] - st['switch_ts']:.0f} 秒")
        return {"event": ev}

    snap, rows = rn.monitor("exp04", label, job, on_tick=on_tick)
    created = snap["created_at"]

    def rate(done_a, ts_a, done_b, ts_b):
        return round((done_b - done_a) / ((ts_b - ts_a) / 60), 3) if ts_a and ts_b and ts_b > ts_a else ""

    first = snap["render"]["first_task_start"]
    end = snap["render"]["last_task_end"] or snap["now"]
    rn.summarize(
        "exp04", label, snap, rows, workers=f"{args.from_n}->{args.to_n}", repeat=args.repeat,
        switch_at_frac=args.switch_at,
        switch_t_sec=round(st["switch_ts"] - created) if st["switch_ts"] else "",
        reached_t_sec=round(st["reached_ts"] - created) if st["reached_ts"] else "",
        recovery_sec=round(st["reached_ts"] - st["switch_ts"]) if st["reached_ts"] else "未達到",
        tasks_per_min_before=rate(0, first, st["switch_done"] or 0, st["switch_ts"]),
        tasks_per_min_after=rate(st["reached_done"] or 0, st["reached_ts"], snap["render"]["done"], end),
    )


def cmd_exp05(rn, args):
    from common.store import Store
    cfg = rn.cfg
    label = f"exp05_{args.cls}_{args.method}_r{args.repeat}"
    max_w = args.max_workers
    if args.method == "dara":
        policy = {"mode": "deadline", "min_workers": 1, "max_workers": max_w}
    else:
        n = int(args.method.replace("fixed", ""))
        policy = {"mode": "fixed", "fixed_workers": n, "min_workers": n, "max_workers": n}
    policy.update({"budget_usd": args.budget, "label": label, "deadline_class": args.cls,
                   "deadline_min": args.deadline_min})

    if not args.dry_run:
        if not cfg.get("dara_table"):
            raise SystemExit("config.json 沒有 dara_table，請先部署 DARA（infra/deploy.ps1）")
        if not args.no_cold:
            rn.wait_cold()

    # 送出前先用模型決定初始 worker 數（避免等 controller 第一次執行）
    model = model_with_price(cfg, rn.market)
    now = time.time()
    snap0 = dara_core.fresh_snapshot(n_tasks(cfg, args.chunk), args.chunk, now)
    first = dara_core.decide(snap0, dict(policy, deadline_ts=now + args.deadline_min * 60), model)
    log(f"{label}：deadline {args.deadline_min} 分鐘、budget ${args.budget}，初始 {first['n']} 台（{first['reason']}）")
    log(f"  模型預估：{first['predicted_remaining_sec'] / 60:.1f} 分鐘、${first['predicted_cost']:.3f}")
    if args.dry_run:
        rn.submit(label, first["n"], args.chunk, dry_run=True)
        return
    job = rn.submit(label, first["n"], args.chunk)
    submit_ts = time.time()
    deadline_ts = submit_ts + args.deadline_min * 60
    store = Store(cfg["dara_table"], cfg.get("region"), cfg.get("profile"))
    store.put_policy(job, dict(policy, deadline_ts=deadline_ts, last_set=first["n"],
                               last_change_ts=submit_ts))
    log(f"已登記到 DARA（{policy['mode']}），controller 每分鐘會檢查一次")
    if rn.cmf:  # 不等 controller（最多 1 分鐘），現在就開機器；之後的增減交給 controller
        cleaned = rn.dl.delete_stopped_workers(cfg["fleet_id"])
        if cleaned:
            log(f"  清掉 {len(cleaned)} 筆已停止的 worker 紀錄（不清的話新機器註冊不進 fleet）")
        out = rn.asg().reconcile(first["n"], None, set())
        log("  ASG：" + ("；".join(out["actions"]) or f"已經有 {out['desired']} 台"))

    snap, rows = rn.monitor("exp05", label, job)
    end = snap["ended_at"] or snap["now"]
    row = rn.summarize("exp05", label, snap, rows, method=args.method, deadline_class=args.cls,
                       repeat=args.repeat, deadline_min=args.deadline_min, budget_usd=args.budget)
    met = end <= deadline_ts
    within = float(row["est_cost_usd"]) <= args.budget
    # 補上是否準時、是否在預算內
    _patch_last_row("exp05", met_deadline=met, within_budget=within,
                    finish_vs_deadline_sec=round(end - deadline_ts))
    log(f"準時：{'是' if met else '否'}（{end - deadline_ts:+.0f} 秒），預算內：{'是' if within else '否'}")
    export_logs(store, job, label, end, row)


def _patch_last_row(exp: str, **fields):
    path = RESULTS / f"{exp}_summary.csv"
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    rows[-1].update({k: v for k, v in fields.items()})
    names = list(rows[0].keys()) + [k for k in fields if k not in rows[0]]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=names)
        w.writeheader()
        w.writerows(rows)


def export_logs(store, job_id: str, label: str, actual_end: float, summary: dict) -> None:
    """把 DARA 每分鐘的決策匯出成 CSV，順便算預測誤差。"""
    logs = store.logs(job_id)
    out = RESULTS / "exp05" / f"{label}_dara_log.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    fields = ["time", "ts", "n", "current", "active", "done", "total", "risk", "reason",
              "predicted_finish_ts", "predicted_cost", "finish_error_sec", "cost_error_usd"]
    final_cost = float(summary.get("est_cost_usd") or 0)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for e in logs:
            e["time"] = now_iso(e.get("ts"))
            if e.get("predicted_finish_ts"):
                e["finish_error_sec"] = round(e["predicted_finish_ts"] - actual_end)
            if e.get("predicted_cost") is not None:
                e["cost_error_usd"] = round(e["predicted_cost"] - final_cost, 4)
            w.writerow(e)
    log(f"DARA 決策紀錄 {len(logs)} 筆 → {out.relative_to(ROOT)}")


def cmd_watch(rn, args):
    snap, rows = rn.monitor(args.exp, args.label, args.job_id)
    rn.summarize(args.exp, args.label, snap, rows, note="watch 接回")


def cmd_estimate(rn, args):
    model = model_with_price(rn.cfg, rn.market)
    print(f"模型版本：{model.get('version')}，價格 ${model.get('price_per_worker_hour')}/worker-hour")
    print(f"{'chunk':>5} {'workers':>7} {'tasks':>5} {'預估分鐘':>8} {'預估費用USD':>10}")
    for c in args.chunk:
        for n in args.workers:
            e = dara_core.estimate(n_tasks(rn.cfg, c), c, n, model)
            print(f"{c:>5} {n:>7} {n_tasks(rn.cfg, c):>5} {e['remaining_sec'] / 60:>8.1f} {e['cost']:>10.3f}")


def cmd_check(rn, args):
    cfg = rn.cfg
    ok = True
    for k in ("farm_id", "queue_id", "fleet_id", "scene_file"):
        if not cfg.get(k) or "請填入" in str(cfg.get(k)):
            print(f"✗ config.json 的 {k} 還沒填")
            ok = False
    if price_per_worker_hour(cfg) <= 0:
        print("! price_per_worker_hour 還是 0：費用會全部算成 0（請依 pricing 頁填入）")
    if cfg.get("scene_file") and not Path(cfg["scene_file"]).exists():
        print(f"✗ 找不到場景檔 {cfg['scene_file']}")
        ok = False
    try:
        f = rn.dl.get_fleet(cfg["fleet_id"])
        print(f"✓ fleet {f['displayName']}：min={f['minWorkerCount']} max={f['maxWorkerCount']} status={f['status']}")
        for a in rn.dl.fleet_associations():
            print(f"  queue-fleet 關聯：{a['fleetId']} → {a['status']}")
        jobs = rn.dl.list_jobs(5)
        print(f"✓ 可以讀取 queue（最近 {len(jobs)} 個 job）")
        if rn.cmf:
            g = rn.asg().group()
            print(f"✓ ASG {cfg['asg_name']}：desired={g['DesiredCapacity']} max={g['MaxSize']} "
                  f"機器 {rn.asg_live()} 台")
    except Exception as e:
        print(f"✗ 呼叫 Deadline Cloud 失敗：{e}")
        print("  → 先執行 aws sso login --profile <profile>，並確認 region / farm / queue ID")
        ok = False
    print("✓ 設定看起來沒問題" if ok else "請修正上面的項目")


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description="DARA 實驗執行器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, chunk_default=1, multi_chunk=False):
        p.add_argument("--repeat", type=int, default=1, help="第幾次重複（寫進 label）")
        p.add_argument("--dry-run", action="store_true", help="只估算，不送出")
        p.add_argument("--no-cold", action="store_true", help="不等 fleet 縮到 0 就開始")
        if multi_chunk:
            p.add_argument("--chunk", type=int, nargs="+", default=[chunk_default])
        else:
            p.add_argument("--chunk", type=int, default=chunk_default)

    sub.add_parser("check")
    p = sub.add_parser("smoke"); common(p)
    p = sub.add_parser("estimate")
    p.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    p.add_argument("--chunk", type=int, nargs="+", default=[1])
    p = sub.add_parser("exp01"); common(p); p.add_argument("--workers", type=int, nargs="+", required=True)
    p = sub.add_parser("exp02"); common(p, 1, multi_chunk=True); p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("exp03"); common(p)
    p.add_argument("--market", choices=["spot", "on-demand", "both"], required=True)
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("exp04"); common(p)
    p.add_argument("--from", dest="from_n", type=int, required=True)
    p.add_argument("--to", dest="to_n", type=int, required=True)
    p.add_argument("--switch-at", type=float, default=0.3, help="進度到多少（0~1）時切換")
    p = sub.add_parser("exp05"); common(p)
    p.add_argument("--class", dest="cls", choices=["loose", "medium", "tight"], required=True)
    p.add_argument("--method", choices=["fixed2", "fixed4", "dara"], required=True)
    p.add_argument("--deadline-min", type=float, required=True)
    p.add_argument("--budget", type=float, required=True)
    p.add_argument("--max-workers", type=int, default=4)
    p = sub.add_parser("watch")
    p.add_argument("--exp", required=True); p.add_argument("--label", required=True)
    p.add_argument("--job-id", required=True)

    args = ap.parse_args()
    cfg = load_config()
    if not cfg:
        raise SystemExit("找不到 config.json：請複製 config.example.json 成 config.json 並填入")
    rn = Runner(cfg)
    try:
        globals()[f"cmd_{args.cmd}"](rn, args)
    except KeyboardInterrupt:
        print("\n已中斷監控（job 仍在雲端執行）。要接回監控請用 watch 指令，或到 Deadline Cloud monitor 取消 job。")


if __name__ == "__main__":
    main()
