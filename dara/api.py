"""DARA REST API Lambda（API Gateway HTTP API，payload v2）。

  GET    /health                    不需 token
  GET    /jobs                      queue 裡最近的 job + DARA 設定
  GET    /jobs/{jobId}              job 詳細狀態、DARA 設定、決策紀錄、即時預測
  POST   /jobs/{jobId}/estimate     {"mode": "cost"|"time"}：先估算台數、時間、費用（不會改任何設定）
  PUT    /jobs/{jobId}/policy       交給 DARA 管理（網頁用 cost / time；實驗腳本另外用 deadline / budget / fixed）
  DELETE /jobs/{jobId}/policy       停止 DARA 管理
  POST   /jobs/{jobId}/max-workers  手動設定 worker 上限 {"n": 4}
  GET    /model                     目前的效能/成本模型

所有請求（/health 除外）都要帶 header：x-dara-token: <部署時產生的 token>
"""
from __future__ import annotations

import hmac
import json
import math
import os
import re
import time

from common.deadline_utils import Deadline, _ts
from common.store import Store
from dara import dara_core
from dara.controller import load_model, make_scaler, process_job, scale_fleet

JOB_RE = re.compile(r"^/jobs/(job-[0-9a-f]{32})(/policy|/max-workers|/estimate)?$")
DEFAULT_MAX_WORKERS = int(os.environ.get("MAX_WORKERS") or 4)  # EC2 配額 8 vCPU = 4 台 2 vCPU worker
ESTIMATE_KEYS = ("n", "predicted_remaining_sec", "predicted_finish_ts", "predicted_cost",
                 "predicted_worker_sec", "reason", "ts")


def clean(v):
    if isinstance(v, float) and (math.isinf(v) or math.isnan(v)):
        return None
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if hasattr(v, "timestamp"):
        return v.timestamp()
    return v


def resp(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(clean(body), ensure_ascii=False)}


def authorized(event) -> bool:
    expected = os.environ.get("API_TOKEN", "")
    if not expected:
        return True
    got = (event.get("headers") or {}).get("x-dara-token", "")
    return hmac.compare_digest(got, expected)


def job_row(j: dict, policy: dict | None) -> dict:
    c = j.get("taskRunStatusCounts") or {}
    return {
        "job_id": j["jobId"], "name": j.get("name"), "status": j.get("taskRunStatus"),
        "created_ts": _ts(j.get("createdAt")), "ended_ts": _ts(j.get("endedAt")),
        "done": c.get("SUCCEEDED", 0), "total": sum(c.values()),
        "running": c.get("RUNNING", 0), "failed": c.get("FAILED", 0),
        "max_workers": j.get("maxWorkerCount"),
        "policy": policy_view(policy),
    }


def policy_view(p: dict | None) -> dict | None:
    if not p:
        return None
    keep = ("mode", "active", "deadline_ts", "budget_usd", "min_workers", "max_workers",
            "fixed_workers", "label", "last_decision", "last_tick_ts", "final", "created_ts",
            "confirmed_estimate")
    return {k: p.get(k) for k in keep if k in p}


def parse_policy(body: dict) -> dict:
    mode = body.get("mode")
    if mode not in dara_core.MODES:
        raise ValueError(f"mode 必須是 {dara_core.MODES}")
    p = {"mode": mode, "label": body.get("label")}
    if body.get("deadline_ts"):
        p["deadline_ts"] = float(body["deadline_ts"])
    elif body.get("deadline_min"):
        p["deadline_ts"] = time.time() + float(body["deadline_min"]) * 60
    if body.get("budget_usd") not in (None, ""):
        p["budget_usd"] = float(body["budget_usd"])
    p["min_workers"] = int(body.get("min_workers") or 1)
    p["max_workers"] = int(body.get("max_workers") or DEFAULT_MAX_WORKERS)
    if isinstance(body.get("estimate"), dict):  # 使用者按「確認」時看到的預估，之後用來算預測誤差
        p["confirmed_estimate"] = {k: body["estimate"][k] for k in ESTIMATE_KEYS if k in body["estimate"]}
    if mode == "fixed":
        p["fixed_workers"] = int(body.get("fixed_workers") or p["min_workers"])
        p["min_workers"] = p["max_workers"] = p["fixed_workers"]
    if mode == "deadline" and "deadline_ts" not in p:
        raise ValueError("deadline 模式需要 deadline_ts 或 deadline_min")
    if mode == "budget" and "budget_usd" not in p:
        raise ValueError("budget 模式需要 budget_usd")
    if not 1 <= p["min_workers"] <= p["max_workers"] <= 100:
        raise ValueError("worker 範圍不合理")
    return p


def handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    # 瀏覽器的 CORS 預檢（preflight）不會帶 token，要直接放行，不然網頁會顯示 Failed to fetch
    if method == "OPTIONS":
        return {"statusCode": 204, "body": "", "headers": {
            "access-control-allow-origin": "*",
            "access-control-allow-methods": "GET,PUT,POST,DELETE,OPTIONS",
            "access-control-allow-headers": "content-type,x-dara-token",
            "access-control-max-age": "600"}}
    if path == "/health":
        return resp(200, {"ok": True, "ts": time.time()})
    if not authorized(event):
        return resp(401, {"error": "token 錯誤：請在網頁右上角設定 API token"})

    store = Store(os.environ["TABLE_NAME"])
    dl = Deadline(os.environ["FARM_ID"], os.environ["QUEUE_ID"])
    try:
        body = json.loads(event.get("body") or "{}") if event.get("body") else {}
    except json.JSONDecodeError:
        return resp(400, {"error": "body 不是合法 JSON"})

    try:
        if path == "/model" and method == "GET":
            return resp(200, load_model(store))

        if path == "/jobs" and method == "GET":
            policies = {p["job_id"]: p for p in store.policies()}
            jobs = dl.list_jobs(limit=30)
            return resp(200, {"jobs": [job_row(j, policies.get(j["jobId"])) for j in jobs],
                              "farm_id": dl.farm_id, "queue_id": dl.queue_id})

        m = JOB_RE.match(path)
        if not m:
            return resp(404, {"error": f"沒有這個路徑 {method} {path}"})
        job_id, sub = m.group(1), m.group(2)

        if sub is None and method == "GET":
            model = load_model(store)
            snap = dl.snapshot(job_id)
            policy = store.get_policy(job_id)
            logs = store.logs(job_id, limit=300)
            for e in logs[:-1]:
                e.pop("candidates", None)
            # 即時預測：有 policy 用 policy，沒有就假設維持目前上限
            pred = None
            if not snap["terminal"] and snap["render"]["total"]:
                cur = snap["max_workers"] if snap["max_workers"] and snap["max_workers"] > 0 else max(1, snap["sessions"]["active"])
                p = policy if policy and policy.get("active") else {"mode": "fixed", "fixed_workers": cur,
                                                                    "min_workers": cur, "max_workers": cur}
                pred = dara_core.decide(snap, p, model)
            snap["render"].pop("durations", None)
            snap["render"].pop("running_elapsed", None)
            return resp(200, {"job": snap, "policy": policy_view(policy), "logs": logs,
                              "prediction": pred,
                              "price_per_worker_hour": model["price_per_worker_hour"],
                              "spent_cost": snap["sessions"]["worker_sec"] / 3600 * model["price_per_worker_hour"]})

        if sub == "/estimate" and method == "POST":
            mode = body.get("mode")
            if mode not in dara_core.WEB_MODES:
                return resp(400, {"error": f"mode 必須是 {dara_core.WEB_MODES}"})
            snap = dl.snapshot(job_id)
            if snap["terminal"]:
                return resp(400, {"error": f"job 已經結束（{snap['task_run_status']}），不需要 DARA"})
            if not snap["render"]["total"]:
                return resp(409, {"error": "job 還在建立中，請過幾秒再按一次"})
            model = load_model(store)
            now = time.time()
            est = {}
            for m_ in dara_core.WEB_MODES:
                d = dara_core.decide(snap, {"mode": m_, "min_workers": 1,
                                            "max_workers": DEFAULT_MAX_WORKERS}, model)
                est[m_] = dict({k: d[k] for k in ESTIMATE_KEYS if k in d}, ts=now,
                               candidates=d["candidates"])
            other = "time" if mode == "cost" else "cost"
            return resp(200, {
                "mode": mode, "estimate": est[mode], "other_mode": other, "other": est[other],
                "spent_cost": snap["sessions"]["worker_sec"] / 3600 * model["price_per_worker_hour"],
                "price_per_worker_hour": model["price_per_worker_hour"],
                "model_version": model.get("version"),
                "progress": {"done": snap["render"]["done"], "total": snap["render"]["total"],
                             "active": snap["sessions"]["active"], "max_workers": snap["max_workers"]},
            })

        if sub == "/policy" and method == "PUT":
            p = parse_policy(body)
            item = store.put_policy(job_id, dict(p, farm_id=dl.farm_id, queue_id=dl.queue_id))
            result = process_job(dl, store, item, load_model(store), scaler=make_scaler())  # 立刻執行一次
            return resp(200, {"policy": policy_view(store.get_policy(job_id)), "decision": result})

        if sub == "/policy" and method == "DELETE":
            store.update_policy(job_id, active=False)
            store.add_log(job_id, {"ts": time.time(), "reason": "使用者停止 DARA 管理"})
            return resp(200, {"ok": True})

        if sub == "/max-workers" and method == "POST":
            n = int(body.get("n", 0))
            if not 1 <= n <= 100:
                return resp(400, {"error": "n 必須在 1~100"})
            dl.set_max_workers(job_id, n)
            scaler = make_scaler()  # CMF：機器台數跟著調
            asg = scale_fleet(dl, scaler, dl.snapshot(job_id), n) if scaler else None
            entry = {"ts": time.time(), "n": n, "applied": True, "reason": f"手動設定 {n} 台"}
            if asg:
                entry["asg"] = asg
            store.add_log(job_id, entry)
            return resp(200, {"ok": True, "n": n, "asg": asg})

        return resp(405, {"error": f"不支援 {method} {path}"})
    except ValueError as e:
        return resp(400, {"error": str(e)})
    except dl.c.exceptions.ResourceNotFoundException:
        return resp(404, {"error": "找不到這個 job（是不是在別的 queue？）"})
    except Exception as e:  # 讓前端看得到錯誤訊息
        return resp(500, {"error": f"{type(e).__name__}: {e}"})
