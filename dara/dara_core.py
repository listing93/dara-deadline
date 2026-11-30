"""DARA 決策核心（純計算，不呼叫 AWS，可以在筆電上直接測）。

流程（對應簡報 "How DARA Makes Resource Decisions"）：
  1. Gather state：由 common.deadline_utils.Deadline.snapshot() 取得
  2. Predict：對每個候選 worker 數 n，模擬剩下的 task 怎麼分給 worker，算出完成時間和總成本
  3. Filter：去掉超過 deadline / budget 的選項
  4. Decide：
       網頁給使用者的兩種模式：
         cost（省錢優先）：總費用最低；費用差不多（priority_tolerance 內）時選較快的
         time（省時優先）：最快完成；時間差不多（priority_tolerance 內）時選較便宜的
       實驗（EXP05）用的模式：
         deadline：來得及的前提下最便宜；budget：預算內最快；fixed：固定台數（baseline）
  5. Apply & log：由 controller.py 呼叫 UpdateJob(maxWorkerCount) 並寫 log
"""
from __future__ import annotations

import heapq
import math
import statistics

DEFAULT_MODEL = {
    "version": "default（尚未用 EXP01/02/04 擬合）",
    "sec_per_frame": 20.0,         # 一格的渲染秒數（EXP02 擬合）
    "chunk_overhead_sec": 15.0,    # 每個 task 的固定開銷：載入場景等（EXP02 擬合）
    "boot_sec": 300.0,             # 新 worker 從要求到開始第一個 task 的秒數（EXP01/04 量測）
    "idle_tail_sec": 60.0,         # worker 做完最後一個 task 後還會計費的秒數（估計值）
    "price_per_worker_hour": 0.0,  # 每台 worker 每小時價格（USD，依 pricing 頁 / 帳單填）
    "efficiency": {},              # {"1": 1.0, "4": 0.97, ...} 多台時每台的相對效率（EXP01 擬合）
    "safety_margin": 0.10,         # 預測剩餘時間再加 10% 當安全邊際
    "cooldown_sec": 180,           # 兩次調整之間至少間隔幾秒（避免來回震盪）
    "min_observed_tasks": 3,       # 已完成幾個 task 之後開始參考實際 task 時間
    "priority_tolerance": 0.05,    # cost/time 模式：和最佳值差 5% 以內視為「差不多」
}

MODES = ("cost", "time", "deadline", "budget", "fixed")
WEB_MODES = ("cost", "time")  # 網頁上給使用者選的兩種


def merged_model(model: dict | None) -> dict:
    m = dict(DEFAULT_MODEL)
    if model:
        m.update({k: v for k, v in model.items() if v is not None})
    return m


def efficiency(model: dict, n: int) -> float:
    eff = model.get("efficiency") or {}
    if not eff or n <= 0:
        return 1.0
    keys = sorted(int(k) for k in eff)
    best = keys[0]
    for k in keys:
        if k <= n:
            best = k
    return max(0.05, float(eff[str(best)] if str(best) in eff else eff[best]))


def task_seconds(model: dict, chunk_size: int, observed: list[float]) -> float:
    """預測一個 task 要多久：模型值和實際觀察值加權平均。"""
    model_t = model["chunk_overhead_sec"] + chunk_size * model["sec_per_frame"]
    obs = [d for d in observed if d and d > 0]
    if len(obs) >= model["min_observed_tasks"]:
        w = min(1.0, len(obs) / 10.0)
        return w * statistics.median(obs) + (1 - w) * model_t
    return model_t


def simulate(n: int, remaining: int, running_left: list[float], idle_active: int,
             task_sec: float, boot_sec: float, idle_tail_sec: float) -> tuple[float, float]:
    """模擬 job 上限設為 n 台時，還要多久做完、未來還要花多少 worker 秒。

    running_left：目前執行中的 task 各還剩幾秒
    idle_active ：已開機但目前沒有 task 的 worker 數
    回傳 (完成所需秒數, 未來的 worker 計費秒數)
    """
    existing = sorted(running_left) + [0.0] * idle_active
    if n <= 0:
        if remaining > 0:
            return math.inf, sum(existing)
        return (max(existing) if existing else 0.0), sum(existing)

    if n <= len(existing):
        # 上限變小：先空下來的 worker 先離開（只做完手上的 task），留下最晚空的 n 台
        existing.sort(reverse=True)
        pool, retiring = existing[:n], existing[n:]
    else:
        # 上限變大：新開的 worker 要 boot_sec 才能接 task；沒有 task 可做就不會開
        new = min(n - len(existing), max(0, remaining))
        pool, retiring = existing + [boot_sec] * new, []

    if remaining > 0 and not pool:
        return math.inf, sum(existing)

    heap = list(pool)
    heapq.heapify(heap)
    for _ in range(remaining):
        t = heapq.heappop(heap)
        heapq.heappush(heap, t + task_sec)
    ends = retiring + list(heap)
    finish = max(ends) if ends else 0.0
    worker_sec = sum(e + idle_tail_sec for e in ends)
    return finish, worker_sec


def state_from_snapshot(snap: dict, model: dict) -> dict:
    """把 Deadline.snapshot() 轉成模擬需要的輸入。"""
    r = snap["render"]
    tsec = task_seconds(model, int(snap.get("chunk_size") or 1), r["durations"])
    running_left = [max(5.0, tsec - e) for e in r["running_elapsed"]]
    # ASSIGNED/STARTING 的 task 還沒有 startedAt，當作剛開始
    running_left += [tsec] * max(0, r["running"] - len(r["running_elapsed"]))
    active = snap["sessions"]["active"]
    idle_active = max(0, active - len(running_left))
    return {
        "now": snap["now"],
        "remaining": r["remaining"],
        "running_left": running_left,
        "idle_active": idle_active,
        "active": active,
        "task_sec": tsec,
        "spent_worker_sec": snap["sessions"]["worker_sec"],
        "current_max": snap.get("max_workers"),
        "done": r["done"],
        "total": r["total"],
    }


def predict(state: dict, model: dict, n: int) -> dict:
    tsec = state["task_sec"] / efficiency(model, n)
    finish_sec, future_ws = simulate(n, state["remaining"], state["running_left"],
                                     state["idle_active"], tsec, model["boot_sec"],
                                     model["idle_tail_sec"])
    price = float(model["price_per_worker_hour"])
    worker_sec = state["spent_worker_sec"] + future_ws
    return {
        "n": n,
        "remaining_sec": finish_sec,
        "finish_ts": state["now"] + finish_sec,
        "cost": worker_sec * price / 3600.0,
        "worker_sec": worker_sec,  # 費用 = worker_sec × 單價；單價還沒填時也能比較誰便宜
    }


def decide(snap: dict, policy: dict, model: dict | None = None) -> dict:
    """主要入口。policy 欄位：mode, deadline_ts, budget_usd, min_workers, max_workers,
    fixed_workers, last_change_ts。回傳要設定的 worker 數和理由。"""
    m = merged_model(model)
    st = state_from_snapshot(snap, m)
    now = st["now"]
    mode = policy.get("mode", "deadline")
    lo = max(1, int(policy.get("min_workers") or 1))
    hi = max(lo, int(policy.get("max_workers") or lo))
    deadline_ts = policy.get("deadline_ts")
    budget = policy.get("budget_usd")
    margin = float(m["safety_margin"])

    def annotate(p):
        p["ok_deadline"] = (deadline_ts is None) or (
            p["finish_ts"] + margin * p["remaining_sec"] <= float(deadline_ts))
        p["ok_budget"] = (budget is None) or (p["cost"] <= float(budget))
        return p

    cands = [annotate(predict(st, m, n)) for n in range(lo, hi + 1)]
    by_n = {p["n"]: p for p in cands}
    risk = None

    tol = float(m.get("priority_tolerance", 0.05))

    if mode == "cost":
        best = min(p["worker_sec"] for p in cands)
        near = [p for p in cands if p["worker_sec"] <= best * (1 + tol) + 1e-6]
        chosen = min(near, key=lambda p: (p["remaining_sec"], p["worker_sec"], p["n"]))
        reason = f"省錢優先：{chosen['n']} 台（費用最低；差距 {tol:.0%} 內選較快的）"
    elif mode == "time":
        best = min(p["remaining_sec"] for p in cands)
        near = [p for p in cands if p["remaining_sec"] <= best * (1 + tol) + 1e-6]
        chosen = min(near, key=lambda p: (p["worker_sec"], p["n"]))
        reason = f"省時優先：{chosen['n']} 台（完成最快；差距 {tol:.0%} 內選較便宜的）"
    elif mode == "fixed":
        n = int(policy.get("fixed_workers") or lo)
        chosen = by_n.get(n) or annotate(predict(st, m, n))
        reason = f"固定 {n} 台（baseline，只記錄預測）"
    elif mode == "budget":
        ok = [p for p in cands if p["ok_budget"]]
        if ok:
            chosen = min(ok, key=lambda p: (p["remaining_sec"], p["cost"], p["n"]))
            reason = f"預算內最快：{chosen['n']} 台"
        else:
            chosen = min(cands, key=lambda p: (p["cost"], p["n"]))
            risk = "BUDGET_AT_RISK"
            reason = f"所有選項都超過預算，選最便宜的 {chosen['n']} 台"
    else:  # deadline
        ok = [p for p in cands if p["ok_deadline"] and p["ok_budget"]]
        ok_dl = [p for p in cands if p["ok_deadline"]]
        if ok:
            chosen = min(ok, key=lambda p: (p["cost"], p["n"]))
            reason = f"來得及且最便宜：{chosen['n']} 台"
        elif ok_dl:
            chosen = min(ok_dl, key=lambda p: (p["cost"], p["n"]))
            risk = "BUDGET_AT_RISK"
            reason = f"來得及但會超過預算，選最便宜的 {chosen['n']} 台"
        else:
            chosen = min(cands, key=lambda p: (p["remaining_sec"], p["cost"]))
            risk = "DEADLINE_AT_RISK"
            reason = f"沒有選項來得及，選最快的 {chosen['n']} 台"

    n = chosen["n"]
    current = st["current_max"]
    current = None if current is None or current < 0 else int(current)

    # 冷卻時間：避免每分鐘來回調整；但「目前設定會趕不上 deadline」時允許立即加 worker
    last_change = policy.get("last_change_ts")
    if (mode != "fixed" and current is not None and n != current and last_change
            and now - float(last_change) < float(m["cooldown_sec"])):
        cur_p = by_n.get(current) or annotate(predict(st, m, current))
        urgent = n > current and not cur_p["ok_deadline"]
        if not urgent:
            reason += f"（冷卻中，維持 {current} 台）"
            n, chosen = current, cur_p

    return {
        "n": n,
        "current": current,
        "changed": current != n,
        "mode": mode,
        "risk": risk,
        "reason": reason,
        "predicted_finish_ts": chosen["finish_ts"],
        "predicted_remaining_sec": chosen["remaining_sec"],
        "predicted_cost": chosen["cost"],
        "predicted_worker_sec": chosen["worker_sec"],
        "task_sec": st["task_sec"],
        "active": st["active"],
        "done": st["done"],
        "total": st["total"],
        "candidates": [
            {"n": p["n"], "finish_ts": round(p["finish_ts"]), "cost": round(p["cost"], 4),
             "ok_deadline": p["ok_deadline"], "ok_budget": p["ok_budget"]}
            for p in cands
        ],
        "model_version": m.get("version"),
    }


def fresh_snapshot(total_tasks: int, chunk_size: int, now: float) -> dict:
    """還沒送出的 job（給 dry-run 估算用）。"""
    return {
        "now": now, "max_workers": None, "chunk_size": chunk_size,
        "render": {"total": total_tasks, "done": 0, "running": 0, "failed": 0,
                   "remaining": total_tasks, "durations": [], "running_elapsed": []},
        "sessions": {"active": 0, "worker_sec": 0.0},
    }


def estimate(total_tasks: int, chunk_size: int, n: int, model: dict | None = None,
             now: float = 0.0) -> dict:
    m = merged_model(model)
    st = state_from_snapshot(fresh_snapshot(total_tasks, chunk_size, now), m)
    return predict(st, m, n)
