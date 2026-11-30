"""把 results/ 裡的實驗結果整理成表格與圖，輸出到 results/report/。

用法：python experiments/analyze.py
需要 matplotlib 才會出圖（pip install matplotlib）；沒有的話只產生 report.md 表格。
"""
from __future__ import annotations

import csv
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
REPORT = RESULTS / "report"

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Microsoft JhengHei", "Noto Sans CJK TC", "PingFang TC", "Arial Unicode MS", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
except ImportError:
    plt = None


def read(name: str) -> list[dict]:
    p = RESULTS / name
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# dara-deadline（CMF 版）的 CSV 欄位名稱不同：讀不到時改讀這些
ALIASES = {"chunk_size": "chunk", "recovery_sec": "response_sec", "switch_t_sec": "change_at_sec"}


def f(r, k):
    for key in (k, ALIASES.get(k)):
        try:
            return float(r[key])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def s(r, k):
    """文字欄位，同樣支援 CMF 版的欄位名稱。"""
    v = r.get(k)
    return v if v not in (None, "") else r.get(ALIASES.get(k, ""), "")


def mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else None


def fmt(x, d=1):
    return "-" if x is None else f"{x:.{d}f}"


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def save(fig, name):
    REPORT.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(REPORT / name, dpi=150)
    plt.close(fig)
    return f"![{name}]({name})"


def exp01(md):
    rows = [r for r in read("exp01_summary.csv") if r.get("status") == "SUCCEEDED"]
    if not rows:
        return
    g = defaultdict(list)
    for r in rows:
        g[int(f(r, "workers"))].append(r)
    ns = sorted(g)
    t = {n: mean(f(r, "total_sec") for r in g[n]) for n in ns}
    rt = {n: mean(f(r, "render_sec") for r in g[n]) for n in ns}
    c = {n: mean(f(r, "est_cost_usd") for r in g[n]) for n in ns}
    u = {n: mean(f(r, "utilization") for r in g[n]) for n in ns}
    base_t, base_r = t.get(ns[0]), rt.get(ns[0])
    md.append("## EXP 01 平行加速\n")
    md.append(table(["workers", "次數", "總時間(分)", "渲染時間(分)", "加速比(總)", "加速比(渲染)", "效率", "費用USD", "利用率"],
                    [[n, len(g[n]), fmt(t[n] / 60), fmt(rt[n] / 60 if rt[n] else None),
                      fmt(base_t / t[n] * ns[0], 2), fmt(base_r / rt[n] * ns[0], 2) if base_r and rt[n] else "-",
                      fmt(base_t / t[n] * ns[0] / n, 2), fmt(c[n], 3), fmt(u[n], 2)] for n in ns]))
    if plt:
        fig, ax = plt.subplots(1, 2, figsize=(10, 4))
        ax[0].plot(ns, [base_t / t[n] * ns[0] for n in ns], "o-", label="總時間")
        if base_r:
            ax[0].plot(ns, [base_r / rt[n] * ns[0] if rt[n] else None for n in ns], "s-", label="只算渲染")
        ax[0].plot(ns, ns, "--", color="gray", label="理想")
        ax[0].set(xlabel="worker 數", ylabel="加速比", title="EXP01 加速比")
        ax[0].legend()
        ax[1].bar([str(n) for n in ns], [c[n] or 0 for n in ns])
        ax[1].set(xlabel="worker 數", ylabel="USD", title="EXP01 每次費用")
        md.append("\n" + save(fig, "exp01.png"))
    md.append("")


def exp02(md):
    rows = [r for r in read("exp02_summary.csv") if r.get("status") == "SUCCEEDED"]
    if not rows:
        return
    g = defaultdict(list)
    for r in rows:
        g[int(f(r, "chunk_size") or 1)].append(r)
    cs = sorted(g)

    def tasks(c):
        r = g[c][0]
        return r.get("tasks") or (math.ceil(f(r, "frames") / c) if f(r, "frames") else "-")

    md.append("## EXP 02 Chunk 大小\n")
    md.append(table(["chunk", "tasks", "次數", "總時間(分)", "平均 task 秒", "每格秒數", "費用USD", "利用率"],
                    [[c, tasks(c), len(g[c]), fmt(mean(f(r, "total_sec") for r in g[c]) / 60),
                      fmt(mean(f(r, "avg_task_sec") for r in g[c])),
                      fmt(mean(f(r, "avg_task_sec") for r in g[c]) / c),
                      fmt(mean(f(r, "est_cost_usd") for r in g[c]), 3),
                      fmt(mean(f(r, "utilization") for r in g[c]), 2)] for c in cs]))
    if plt:
        fig, ax = plt.subplots(1, 2, figsize=(10, 4))
        ax[0].plot(cs, [mean(f(r, "total_sec") for r in g[c]) / 60 for c in cs], "o-")
        ax[0].set(xlabel="chunk size", ylabel="分鐘", title="EXP02 總時間")
        ax[1].plot(cs, [mean(f(r, "avg_task_sec") for r in g[c]) / c for c in cs], "o-")
        ax[1].set(xlabel="chunk size", ylabel="秒/格", title="EXP02 每格平均秒數（越低開銷越小）")
        md.append("\n" + save(fig, "exp02.png"))
    md.append("")


def exp03(md):
    rows = read("exp03_summary.csv")
    if not rows:
        return
    g = defaultdict(list)
    for r in rows:
        g[r["label"].split("_")[1]].append(r)
    md.append("## EXP 03 Spot / On-Demand\n")
    md.append(table(["market", "次數", "成功", "總時間(分)", "worker-hours", "費用USD", "重試次數", "失敗 task"],
                    [[m, len(v), sum(r["status"] == "SUCCEEDED" for r in v),
                      fmt(mean(f(r, "total_sec") for r in v) / 60), fmt(mean(f(r, "worker_hours") for r in v), 3),
                      fmt(mean(f(r, "est_cost_usd") for r in v), 3), sum(int(f(r, "retries") or 0) for r in v),
                      sum(int(f(r, "failed_tasks") or 0) for r in v)] for m, v in sorted(g.items())]))
    md.append("")


def exp04(md):
    rows = read("exp04_summary.csv")
    if not rows:
        return
    md.append("## EXP 04 動態調整\n")
    md.append(table(["label", "切換", "切換時間(s)", "恢復時間(s)", "切換前 task/分", "切換後 task/分", "總時間(分)"],
                    [[r["label"],
                      r["workers"] if "->" in str(r["workers"]) else f"{r['workers']}->{r.get('change_to', '')}",
                      s(r, "switch_t_sec"), s(r, "recovery_sec"),
                      r.get("tasks_per_min_before", "-"), r.get("tasks_per_min_after", "-"),
                      fmt(f(r, "total_sec") / 60 if f(r, "total_sec") else None)] for r in rows]))
    if plt:
        for r in rows:
            ts = read(f"exp04/{r['label']}.csv")
            if not ts:
                continue
            t = [f(x, "t_sec") / 60 for x in ts]
            fig, ax = plt.subplots(figsize=(8, 4))
            ax.step(t, [f(x, "max_workers") for x in ts], where="post", label="設定上限")
            ax.step(t, [f(x, "active_workers") for x in ts], where="post", label="實際 worker")
            ax2 = ax.twinx()
            ax2.plot(t, [f(x, "done") / f(x, "total") * 100 if f(x, "total") else 0 for x in ts], ":", color="gray", label="進度%")
            ax2.set_ylabel("進度 %")
            ax.set(xlabel="分鐘", ylabel="worker 數", title=f"EXP04 {r['label']}")
            ax.legend(loc="upper left")
            md.append("\n" + save(fig, f"{r['label']}.png"))
    md.append("")


def exp05(md):
    rows = [r for r in read("exp05_summary.csv")]
    if not rows:
        return
    g = defaultdict(list)
    for r in rows:
        g[(r["deadline_class"], r["method"])].append(r)
    classes = [c for c in ("loose", "medium", "tight") if any(k[0] == c for k in g)]
    methods = [m for m in ("fixed2", "fixed4", "dara") if any(k[1] == m for k in g)]
    md.append("## EXP 05 DARA vs 固定 worker\n")
    out = []
    for c in classes:
        for m in methods:
            v = g.get((c, m), [])
            if not v:
                continue
            ontime = sum(str(r.get("met_deadline")) == "True" for r in v)
            out.append([c, m, len(v), f"{ontime}/{len(v)}", fmt(mean(f(r, "total_sec") for r in v) / 60),
                        fmt(mean(f(r, "est_cost_usd") for r in v), 3), fmt(mean(f(r, "worker_hours") for r in v), 3),
                        fmt(mean(f(r, "utilization") for r in v), 2), fmt(mean(f(r, "peak_active") for r in v), 1)])
    md.append(table(["deadline", "方法", "次數", "準時", "總時間(分)", "費用USD", "worker-hours", "利用率", "最多 worker"], out))

    # 預測誤差（DARA 每分鐘的預測 vs 實際）
    errs = []
    for r in rows:
        if r["method"] != "dara":
            continue
        for e in read(f"exp05/{r['label']}_dara_log.csv"):
            fe, ce = f(e, "finish_error_sec"), f(e, "cost_error_usd")
            done, total = f(e, "done"), f(e, "total")
            if fe is not None and total:
                errs.append((done / total, fe, ce))
    if errs:
        md.append("\n### DARA 預測誤差（依進度分組）\n")
        buckets = defaultdict(list)
        for p, fe, ce in errs:
            buckets[min(3, int(p * 4))].append((fe, ce))
        names = ["0-25%", "25-50%", "50-75%", "75-100%"]
        md.append(table(["進度", "筆數", "完成時間平均絕對誤差(秒)", "費用平均絕對誤差(USD)"],
                        [[names[b], len(v), fmt(mean(abs(x[0]) for x in v), 0),
                          fmt(mean(abs(x[1]) for x in v if x[1] is not None), 4)] for b, v in sorted(buckets.items())]))
    if plt and out:
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        w = 0.8 / max(1, len(methods))
        for i, m in enumerate(methods):
            xs = [j + i * w for j in range(len(classes))]
            ontime = [sum(str(r.get("met_deadline")) == "True" for r in g.get((c, m), [])) / max(1, len(g.get((c, m), []))) * 100 for c in classes]
            cost = [mean(f(r, "est_cost_usd") for r in g.get((c, m), [])) or 0 for c in classes]
            ax[0].bar(xs, ontime, w, label=m)
            ax[1].bar(xs, cost, w, label=m)
        for a, title, yl in ((ax[0], "準時率", "%"), (ax[1], "平均費用", "USD")):
            a.set_xticks([j + w * (len(methods) - 1) / 2 for j in range(len(classes))], classes)
            a.set(title=f"EXP05 {title}", ylabel=yl)
            a.legend()
        md.append("\n" + save(fig, "exp05.png"))
    md.append("")


def main():
    if not RESULTS.exists():
        raise SystemExit("還沒有 results/ 資料夾，請先跑實驗")
    REPORT.mkdir(parents=True, exist_ok=True)
    md = ["# DARA 實驗結果（自動產生）\n"]
    if not plt:
        md.append("> 沒有安裝 matplotlib，只產生表格。\n")
    for fn in (exp01, exp02, exp03, exp04, exp05):
        fn(md)
    (REPORT / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"已產生 {(REPORT / 'report.md').relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
