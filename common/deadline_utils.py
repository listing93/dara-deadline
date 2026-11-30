"""Deadline Cloud 共用工具（實驗腳本、DARA controller、API Lambda 都用這支）。

只依賴 boto3。所有時間都轉成 epoch 秒（float）。
"""
from __future__ import annotations

import time
from datetime import datetime

import boto3

TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELED", "SUSPENDED", "NOT_COMPATIBLE"}
ACTIVE_JOB_STATUSES = {"PENDING", "READY", "ASSIGNED", "STARTING", "SCHEDULED", "RUNNING", "INTERRUPTING"}
BUSY_WORKER_STATUSES = {"CREATED", "STARTED", "RUNNING", "IDLE", "STOPPING", "NOT_RESPONDING"}


def _ts(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.timestamp()
    return float(v)


def param_value(job: dict, name: str, default=None):
    """從 GetJob 的 parameters 取出值，例如 {"ChunkSize": {"int": "5"}} -> 5。"""
    p = (job.get("parameters") or {}).get(name)
    if not p:
        return default
    if "int" in p:
        return int(p["int"])
    if "float" in p:
        return float(p["float"])
    for k in ("string", "path", "bool", "rangeExpr"):
        if k in p:
            return p[k]
    return default


class Deadline:
    def __init__(self, farm_id: str, queue_id: str, region: str | None = None,
                 profile: str | None = None):
        session = boto3.Session(profile_name=profile or None, region_name=region or None)
        self.c = session.client("deadline")
        self.farm_id = farm_id
        self.queue_id = queue_id

    # ---------- 基本操作 ----------
    def _ids(self, job_id: str) -> dict:
        return {"farmId": self.farm_id, "queueId": self.queue_id, "jobId": job_id}

    def get_job(self, job_id: str) -> dict:
        return self.c.get_job(**self._ids(job_id))

    def set_max_workers(self, job_id: str, n: int) -> float:
        """改 job 的 worker 上限，回傳呼叫的時間（epoch 秒）。"""
        self.c.update_job(**self._ids(job_id), maxWorkerCount=int(n))
        return time.time()

    def list_jobs(self, limit: int = 50) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_jobs").paginate(
                farmId=self.farm_id, queueId=self.queue_id):
            out.extend(page.get("jobs", []))
            if len(out) >= limit:
                break
        out.sort(key=lambda j: _ts(j.get("createdAt")) or 0, reverse=True)
        return out[:limit]

    def list_sessions(self, job_id: str) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_sessions").paginate(**self._ids(job_id)):
            out.extend(page.get("sessions", []))
        return out

    def list_steps(self, job_id: str) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_steps").paginate(**self._ids(job_id)):
            out.extend(page.get("steps", []))
        return out

    def list_tasks(self, job_id: str, step_id: str) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_tasks").paginate(**self._ids(job_id), stepId=step_id):
            out.extend(page.get("tasks", []))
        return out

    # ---------- Fleet ----------
    def fleet_workers(self, fleet_id: str) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_workers").paginate(
                farmId=self.farm_id, fleetId=fleet_id):
            out.extend(page.get("workers", []))
        return out

    def delete_stopped_workers(self, fleet_id: str, workers: list[dict] | None = None) -> list[str]:
        """CMF：機器關掉後，worker 紀錄會以 STOPPED 留在 fleet，而且照樣算進 fleet 的 maxWorkerCount。
        累積到上限後，新開的機器會被拒絕註冊（ConflictException），只會空轉。把這些紀錄刪掉。"""
        deleted = []
        for w in (self.fleet_workers(fleet_id) if workers is None else workers):
            if w.get("status") != "STOPPED":
                continue
            try:
                self.c.delete_worker(farmId=self.farm_id, fleetId=fleet_id, workerId=w["workerId"])
                deleted.append(w["workerId"])
            except Exception:  # 剛好被別人刪掉、或狀態剛改變：下一分鐘再試
                pass
        return deleted

    def active_jobs(self, limit: int = 50) -> list[dict]:
        return [j for j in self.list_jobs(limit=limit) if j.get("taskRunStatus") in ACTIVE_JOB_STATUSES]

    def busy_workers(self) -> set[str]:
        """queue 裡還沒結束的 job 中，有開著 session 的 worker（CMF 減台數時不能關這些機器）。"""
        busy = set()
        for j in self.active_jobs():
            for s in self.list_sessions(j["jobId"]):
                if s.get("lifecycleStatus") != "ENDED" and s.get("workerId"):
                    busy.add(s["workerId"])
        return busy

    def fleet_busy_count(self, fleet_id: str) -> int:
        return sum(1 for w in self.fleet_workers(fleet_id) if w.get("status") in BUSY_WORKER_STATUSES)

    def get_fleet(self, fleet_id: str) -> dict:
        return self.c.get_fleet(farmId=self.farm_id, fleetId=fleet_id)

    def set_fleet_max(self, fleet_id: str, max_workers: int, min_workers: int = 0) -> None:
        self.c.update_fleet(farmId=self.farm_id, fleetId=fleet_id,
                            minWorkerCount=min_workers, maxWorkerCount=max_workers)

    def set_fleet_association(self, fleet_id: str, active: bool) -> None:
        status = "ACTIVE" if active else "STOP_SCHEDULING_AND_COMPLETE_TASKS"
        self.c.update_queue_fleet_association(farmId=self.farm_id, queueId=self.queue_id,
                                              fleetId=fleet_id, status=status)

    def fleet_associations(self) -> list[dict]:
        out = []
        for page in self.c.get_paginator("list_queue_fleet_associations").paginate(
                farmId=self.farm_id, queueId=self.queue_id):
            out.extend(page.get("queueFleetAssociations", []))
        return out

    # ---------- 一次抓齊 job 狀態（監控和 DARA 都用這個） ----------
    def snapshot(self, job_id: str, render_step: str = "Render", now: float | None = None) -> dict:
        now = now or time.time()
        job = self.get_job(job_id)
        counts = job.get("taskRunStatusCounts", {}) or {}

        steps = self.list_steps(job_id)
        step = next((s for s in steps if s.get("name") == render_step), steps[0] if steps else None)
        tasks = self.list_tasks(job_id, step["stepId"]) if step else []

        durations, running_elapsed, task_starts, task_ends = [], [], [], []
        done = running = failed = 0
        for t in tasks:
            st, en, rs = _ts(t.get("startedAt")), _ts(t.get("endedAt")), t.get("runStatus")
            if st:
                task_starts.append(st)
            if rs == "SUCCEEDED":
                done += 1
                if st and en:
                    durations.append(en - st)
                    task_ends.append(en)
            elif rs in ("RUNNING", "STARTING", "ASSIGNED", "SCHEDULED"):
                running += 1
                if st and rs == "RUNNING":
                    running_elapsed.append(max(0.0, now - st))
            elif rs in ("FAILED", "CANCELED", "NOT_COMPATIBLE"):
                failed += 1

        sessions = self.list_sessions(job_id)
        active = 0
        worker_sec = 0.0
        session_starts = []
        for s in sessions:
            st, en = _ts(s.get("startedAt")), _ts(s.get("endedAt"))
            if st:
                session_starts.append(st)
                worker_sec += (en or now) - st
            if s.get("lifecycleStatus") != "ENDED":
                active += 1

        return {
            "job_id": job_id,
            "name": job.get("name"),
            "now": now,
            "task_run_status": job.get("taskRunStatus"),
            "lifecycle_status": job.get("lifecycleStatus"),
            "terminal": job.get("taskRunStatus") in TERMINAL_STATUSES,
            "created_at": _ts(job.get("createdAt")),
            "started_at": _ts(job.get("startedAt")),
            "ended_at": _ts(job.get("endedAt")),
            "max_workers": job.get("maxWorkerCount"),
            "job_counts": counts,
            "chunk_size": param_value(job, "ChunkSize", 1),
            "frame_start": param_value(job, "FrameStart", 1),
            "frame_end": param_value(job, "FrameEnd", 1),
            "render": {
                "step_id": step["stepId"] if step else None,
                "total": len(tasks),
                "done": done,
                "running": running,
                "failed": failed,
                "remaining": max(0, len(tasks) - done - running - failed),
                "durations": durations,
                "running_elapsed": running_elapsed,
                "first_task_start": min(task_starts) if task_starts else None,
                "last_task_end": max(task_ends) if task_ends else None,
                "ended_at": _ts(step.get("endedAt")) if step else None,
                "retries": sum(int(t.get("failureRetryCount") or 0) for t in tasks),
            },
            "sessions": {
                "count": len(sessions),
                "active": active,
                "worker_sec": worker_sec,
                "first_start": min(session_starts) if session_starts else None,
            },
        }
