"""DARA controller Lambda：EventBridge 每分鐘觸發一次。

對 DynamoDB 裡每個 active 的 policy：
  讀 job 狀態 → dara_core.decide() → 需要時呼叫 UpdateJob(maxWorkerCount)
  → CMF：調整 ASG，讓機器台數跟上（見 common/asg.py）→ 寫決策 log
環境變數：TABLE_NAME, FARM_ID, QUEUE_ID, PRICE_PER_WORKER_HOUR（模型沒填價格時使用）
         ASG_NAME, FLEET_ID（customer-managed fleet 才需要；沒設定時只改 maxWorkerCount）
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from common.asg import Asg
from common.deadline_utils import Deadline
from common.store import Store
from dara import dara_core

log = logging.getLogger()
log.setLevel(logging.INFO)


def load_model(store: Store) -> dict:
    model = None
    try:
        model = store.get_model()
    except Exception:  # 讀不到就用打包進來的 model.json
        log.exception("讀取 DynamoDB 模型失敗")
    if not model:
        p = Path(__file__).with_name("model.json")
        model = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    model = dara_core.merged_model(model)
    if not model.get("price_per_worker_hour"):
        model["price_per_worker_hour"] = float(os.environ.get("PRICE_PER_WORKER_HOUR") or 0)
    return model


def _slim(decision: dict) -> dict:
    return {k: v for k, v in decision.items() if k != "candidates"}


def make_scaler() -> Asg | None:
    """CMF：有設定 ASG_NAME 時，DARA 也要開/關 ASG 的機器。"""
    name = os.environ.get("ASG_NAME")
    return Asg(name) if name else None


def scale_fleet(dl: Deadline, scaler: Asg | None, snap: dict, n: int) -> dict | None:
    """讓 ASG 的機器台數跟上 DARA 決定的 n 台。

    job 進行中：目標 = min(n, 還沒做完的 task 數)，最後幾個 task 時多的機器會先關掉。
    job 結束：queue 沒有其他 job 在跑才關到 0，免得關掉別的 job 的機器。
    出錯時只記錄，不影響 maxWorkerCount 的設定。
    """
    if scaler is None:
        return None
    try:
        if snap["terminal"]:
            others = [j for j in dl.active_jobs() if j.get("jobId") != snap["job_id"]]
            if others:
                return {"actions": [f"queue 還有 {len(others)} 個 job 在跑，不關機器"]}
            target = 0
        else:
            r = snap["render"]
            target = min(int(n), r["running"] + r["remaining"])
        fleet_id = os.environ.get("FLEET_ID")
        workers = dl.fleet_workers(fleet_id) if fleet_id else None
        cleaned = []
        if workers is not None:
            # 已停止的 worker 紀錄會佔掉 fleet 的名額，不清掉新機器會註冊不進來
            cleaned = dl.delete_stopped_workers(fleet_id, workers)
            workers = [w for w in workers if w.get("workerId") not in cleaned]
        busy = dl.busy_workers() if workers is not None else set()
        out = scaler.reconcile(target, workers, busy)
        if cleaned:
            out["actions"] = [f"清掉 {len(cleaned)} 筆已停止的 worker 紀錄"] + list(out.get("actions", []))
        return out
    except Exception as e:
        log.exception("調整 ASG 失敗")
        return {"error": f"{type(e).__name__}: {e}"[:500]}


def process_job(dl: Deadline, store: Store, policy: dict, model: dict, now: float | None = None,
                scaler: Asg | None = None) -> dict:
    now = now or time.time()
    job_id = policy["job_id"]
    snap = dl.snapshot(job_id, now=now)
    price = float(model["price_per_worker_hour"])

    if snap["terminal"]:
        end = snap["ended_at"] or now
        cost = snap["sessions"]["worker_sec"] / 3600 * price
        final = {
            "ts": now, "final": True, "status": snap["task_run_status"],
            "ended_ts": end, "worker_sec": snap["sessions"]["worker_sec"], "cost": cost,
            "met_deadline": (end <= policy["deadline_ts"]) if policy.get("deadline_ts") else None,
            "within_budget": (cost <= policy["budget_usd"]) if policy.get("budget_usd") else None,
            "done": snap["render"]["done"], "total": snap["render"]["total"],
            "reason": f"job 結束（{snap['task_run_status']}），DARA 停止管理",
        }
        est = policy.get("confirmed_estimate") or {}
        if est.get("predicted_finish_ts"):  # 和使用者按「確認開始」時看到的預估比較
            final["finish_error_sec"] = end - float(est["predicted_finish_ts"])
        if est.get("predicted_cost") is not None:
            final["cost_error_usd"] = cost - float(est["predicted_cost"])
        asg = scale_fleet(dl, scaler, snap, 0)
        if asg:
            final["asg"] = asg
        store.add_log(job_id, final)
        store.update_policy(job_id, active=False, final=final, last_tick_ts=now)
        return final

    if snap["render"]["total"] == 0:
        entry = {"ts": now, "reason": "job 還在建立中，下一分鐘再檢查"}
        store.update_policy(job_id, last_tick_ts=now, last_decision=entry)
        return entry

    d = dara_core.decide(snap, policy, model)
    applied = False
    if d["changed"]:
        dl.set_max_workers(job_id, d["n"])
        applied = True
        store.update_policy(job_id, last_change_ts=now, last_set=d["n"])

    # CMF：每分鐘都對一次 ASG（減台數要等機器閒下來，可能要好幾分鐘才關完）
    asg = scale_fleet(dl, scaler, snap, d["n"])
    entry = dict(d, ts=now, applied=applied, worker_sec=snap["sessions"]["worker_sec"],
                 spent_cost=snap["sessions"]["worker_sec"] / 3600 * price,
                 running=snap["render"]["running"])
    if asg:
        entry["asg"] = asg
    store.add_log(job_id, entry)
    store.update_policy(job_id, last_tick_ts=now, last_decision=_slim(entry))
    log.info("job %s: n=%s current=%s active=%s done=%s/%s risk=%s %s", job_id, d["n"], d["current"],
             d["active"], d["done"], d["total"], d["risk"], d["reason"])
    if asg:
        log.info("job %s: ASG %s", job_id, asg.get("error") or "；".join(asg.get("actions") or []) or
                 f"不用調整（目標 {asg.get('target')} 台、現有 {asg.get('live')} 台）")
    return entry


def handler(event, context):
    store = Store(os.environ["TABLE_NAME"])
    dl = Deadline(os.environ["FARM_ID"], os.environ["QUEUE_ID"])
    model = load_model(store)
    scaler = make_scaler()
    processed, errors = 0, 0
    for policy in store.policies(active_only=True):
        try:
            process_job(dl, store, policy, model, scaler=scaler)
            processed += 1
        except Exception as e:
            errors += 1
            log.exception("處理 %s 失敗", policy.get("job_id"))
            try:
                store.add_log(policy["job_id"], {"ts": time.time(), "error": str(e)[:500],
                                                 "reason": "controller 錯誤"})
            except Exception:
                pass
    return {"processed": processed, "errors": errors, "model_version": model.get("version")}
