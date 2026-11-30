"""用 EXP01 / EXP02 / EXP04 的結果擬合 DARA 的效能與成本模型，寫入 dara/model.json。

讀得懂兩種 summary CSV：
  - 本資料夾 experiments/run.py 寫的（chunk_size、worker_sec、recovery_sec、workers 寫成 "2->6"）
  - dara-deadline（CMF 版）寫的（chunk、worker_hours、response_sec、workers + change_to）

用法：
  python experiments/fit_model.py                                # 讀 results/，擬合並寫入 dara/model.json
  python experiments/fit_model.py --results dara-deadline/results
  python experiments/fit_model.py --market on-demand             # 單價改用 On-Demand
  python experiments/fit_model.py --upload                       # 同時上傳到 DynamoDB（DARA controller 會讀這份）
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.config import load_config, price_per_worker_hour  # noqa: E402
from dara import dara_core  # noqa: E402

RESULTS = ROOT / "results"


def read(results: Path, exp: str) -> list[dict]:
    p = results / f"{exp}_summary.csv"
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if r.get("status") == "SUCCEEDED"]


def num(r: dict, *keys: str):
    """依序找第一個有數字的欄位（兩種 CSV 的欄位名稱不同）。"""
    for k in keys:
        try:
            v = r.get(k)
            if v not in (None, ""):
                return float(v)
        except (TypeError, ValueError):
            pass
    return None


def chunk_of(r: dict) -> float:
    return num(r, "chunk_size", "chunk") or 1.0


def workers_of(r: dict) -> tuple[int | None, int | None]:
    """回傳 (一開始幾台, 中途改成幾台)；沒有改台數時第二個是 None。"""
    w = str(r.get("workers") or "")
    if "->" in w:
        a, b = w.split("->", 1)
        return int(float(a)), int(float(b))
    a, b = num(r, "workers"), num(r, "change_to")
    return (int(a) if a else None), (int(b) if b else None)


def tasks_of(r: dict) -> float | None:
    t = num(r, "tasks")
    if t:
        return t
    frames = num(r, "frames")
    return float(math.ceil(frames / chunk_of(r))) if frames else None


def first_latency(r: dict) -> float | None:
    """送出 job 到第一個 task 開始的秒數；沒記錄時用 total_sec - render_sec。"""
    lat = num(r, "first_task_latency_sec")
    if lat:
        return lat
    tot, ren = num(r, "total_sec"), num(r, "render_sec")
    return tot - ren if tot and ren and tot > ren else None


def linfit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b  # 截距（每個 task 的固定開銷）, 斜率（每格秒數）


def default_price(cfg: dict, market: str | None) -> float:
    """config.json 沒填單價時，改讀 dara-deadline 的設定（CMF 雪梨的 c6a.large 價格）。"""
    p = price_per_worker_hour(cfg, market)
    if p:
        return p
    for path in (ROOT / "dara-deadline" / "config.json", ROOT / "dara-deadline" / "config.example.json"):
        if path.exists():
            p = price_per_worker_hour(json.loads(path.read_text(encoding="utf-8-sig")), market)
            if p:
                return p
    return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=RESULTS, help="summary CSV 所在資料夾（預設 results/）")
    ap.add_argument("--market", choices=("spot", "on-demand"), help="單價用哪一種（預設 config 的 fleet_market）")
    ap.add_argument("--upload", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    e1, e2, e4 = read(args.results, "exp01"), read(args.results, "exp02"), read(args.results, "exp04")
    if not e1 and not e2:
        raise SystemExit(f"找不到成功的 EXP01/EXP02 結果（{args.results / 'exp01_summary.csv'}）")

    model = dict(dara_core.DEFAULT_MODEL)
    notes = []

    # 1) 每格秒數 + 每個 task 固定開銷：avg_task_sec = overhead + chunk * sec_per_frame
    pts = [(chunk_of(r), num(r, "avg_task_sec")) for r in e1 + e2]
    pts = [(c, t) for c, t in pts if c and t]
    fit = linfit([c for c, _ in pts], [t for _, t in pts]) if len({c for c, _ in pts}) >= 2 else None
    if fit and fit[0] >= 0 and fit[1] > 0:
        model["chunk_overhead_sec"], model["sec_per_frame"] = round(fit[0], 2), round(fit[1], 2)
        notes.append(f"task 時間 = {fit[0]:.1f}s + chunk × {fit[1]:.2f}s（{len(pts)} 筆）")
    elif pts:
        per_frame = statistics.median(t / c for c, t in pts)
        model["chunk_overhead_sec"], model["sec_per_frame"] = 0.0, round(per_frame, 2)
        notes.append("只有一種 chunk size（或擬合結果不合理），固定開銷先設 0；做完 EXP02 再擬合一次")
    else:
        notes.append("沒有 avg_task_sec，每格秒數沿用預設值")

    # 2) 開機延遲：EXP01/02 送出到第一個 task 開始 + EXP04 擴充時新 worker 開始接 task 的時間
    lat = [x for x in (first_latency(r) for r in e1 + e2) if x]
    rec = []
    for r in e4:
        a, b = workers_of(r)
        x = num(r, "recovery_sec", "response_sec")
        if a and b and a < b and x:
            rec.append(x)
    boots = lat + rec
    if boots:
        model["boot_sec"] = round(statistics.median(boots), 1)
        notes.append(f"開機延遲中位數 {model['boot_sec']}s（範圍 {min(boots):.0f}～{max(boots):.0f}s；"
                     f"first task {len(lat)} 筆、EXP04 擴充 {len(rec)} 筆）")

    # 3) 多台效率：EXP01 同 chunk 下，n 台實際加速倍數 ÷ n（含 worker 沒同時開好的損失）
    #    沒有 render_sec 時，退回用平均 task 時間比較
    ren_by_n: dict[int, list[float]] = {}
    task_by_n: dict[int, list[float]] = {}
    for r in e1:
        n, _ = workers_of(r)
        if not n:
            continue
        if num(r, "render_sec"):
            ren_by_n.setdefault(n, []).append(num(r, "render_sec"))
        if num(r, "avg_task_sec"):
            task_by_n.setdefault(n, []).append(num(r, "avg_task_sec"))
    if 1 in ren_by_n:
        r1 = statistics.mean(ren_by_n[1])
        model["efficiency"] = {str(n): round(min(1.0, r1 / (n * statistics.mean(v))), 3)
                               for n, v in sorted(ren_by_n.items())}
        notes.append(f"多台效率（加速倍數 ÷ 台數）{model['efficiency']}")
    elif 1 in task_by_n:
        t1 = statistics.mean(task_by_n[1])
        model["efficiency"] = {str(n): round(min(1.0, t1 / statistics.mean(v)), 3)
                               for n, v in sorted(task_by_n.items())}
        notes.append(f"多台效率（平均 task 時間比）{model['efficiency']}")

    # 4) 每台 worker 做完後還在計費的秒數。
    #    舊格式有 worker_sec/sessions 可以直接算；CMF 版的實驗腳本一做完就把 ASG 關掉，
    #    量到的尾巴比 DARA 實際運作（每分鐘檢查一次）短，所以 CMF 資料不擬合，沿用預設 60 秒。
    tails = []
    for r in e1 + e2:
        ws, tasks, avg, ses = num(r, "worker_sec"), num(r, "tasks"), num(r, "avg_task_sec"), num(r, "sessions")
        if ws and tasks and avg and ses:
            tails.append(max(0.0, (ws - tasks * avg) / ses))
    if tails:
        model["idle_tail_sec"] = round(statistics.median(tails), 1)
        notes.append(f"每個 session 額外計費 {model['idle_tail_sec']}s")
    else:
        notes.append(f"沒有 worker_sec/sessions 欄位，做完後的計費尾巴沿用 {model['idle_tail_sec']}s（DARA 每分鐘檢查一次）")

    market = args.market or cfg.get("fleet_market")
    model["price_per_worker_hour"] = default_price(cfg, market)
    notes.append(f"單價 {model['price_per_worker_hour']} USD / worker-hour（{market or 'spot'}）")
    model["version"] = time.strftime("fit-%Y%m%d-%H%M")
    model["fitted_from"] = {"exp01": len(e1), "exp02": len(e2), "exp04": len(e4)}

    # 5) 回測：用模型預測 EXP01 / EXP02 每一次的總時間（送出到做完），算誤差
    print(f"{'label':<22}{'實際總秒數':>10}{'預測':>10}{'誤差%':>8}")
    errs = []
    for r in e1 + e2:
        (n, _), tasks, actual = workers_of(r), tasks_of(r), num(r, "total_sec")
        if not (n and tasks and actual):
            continue
        pred = dara_core.estimate(int(tasks), int(chunk_of(r)), n, model)["remaining_sec"]
        err = (pred - actual) / actual * 100
        errs.append(abs(err))
        print(f"{r['label']:<22}{actual:>10.0f}{pred:>10.0f}{err:>8.1f}")
    if errs:
        model["backtest_mape_pct"] = round(statistics.mean(errs), 1)
        print(f"平均絕對誤差 MAPE = {model['backtest_mape_pct']}%")

    out = ROOT / "dara" / "model.json"
    out.write_text(json.dumps(model, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n".join(["", "擬合結果："] + [f"  - {n}" for n in notes]))
    print(f"已寫入 {out.relative_to(ROOT)}")

    if args.upload:
        from common.store import Store
        if not cfg.get("dara_table"):
            raise SystemExit("config.json 沒有 dara_table，請先部署 DARA")
        Store(cfg["dara_table"], cfg.get("region"), cfg.get("profile")).put_model(model)
        print("已上傳到 DynamoDB，DARA controller 下一分鐘開始使用新模型")


if __name__ == "__main__":
    main()
