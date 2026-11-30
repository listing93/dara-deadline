"""離線模擬器：不用 AWS、不花錢，就能測試 DARA 的決策是否合理。

  python dara/simulate.py --deadline-min 30 --budget 3
  python dara/simulate.py --mode fixed --fixed 4 --deadline-min 30

模擬的行為（和 Deadline Cloud 相同的假設）：
  - 新 worker 要 boot_sec（加上隨機誤差）才會開始接 task
  - 上限調低時，worker 做完手上的 task 才離開
  - 每個 task 的時間 = 真實平均值 ×（0.85~1.15 的隨機誤差）
DARA 每 60 秒決策一次，和雲端 controller 一樣。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dara import dara_core  # noqa: E402


class FakeJob:
    def __init__(self, tasks: int, chunk: int, task_sec: float, boot_sec: float, seed: int = 1):
        self.rng = random.Random(seed)
        self.tasks, self.chunk = tasks, chunk
        self.task_sec, self.boot_sec = task_sec, boot_sec
        self.t = 0.0
        self.max_workers = 1
        self.queue = list(range(tasks))
        self.done: list[float] = []
        self.workers: list[dict] = []  # {ready_at, task_end, started}
        self.worker_sec = 0.0
        self.ended_at = None

    def set_max(self, n: int):
        self.max_workers = n

    def step(self, dt: float = 1.0):
        alive = [w for w in self.workers if not w.get("gone")]
        # 需要更多 worker 就開機（有 task 才開）
        want = min(self.max_workers, len(alive) + len(self.queue))
        for _ in range(max(0, want - len(alive))):
            self.workers.append({"ready_at": self.t + self.boot_sec * self.rng.uniform(0.85, 1.25),
                                 "task_end": None, "started": None})
        alive = [w for w in self.workers if not w.get("gone")]
        for w in alive:
            if w["task_end"] is not None and self.t >= w["task_end"]:
                self.done.append(w["task_end"] - w["started"])
                w["task_end"] = None
            if w["task_end"] is None and self.t >= w["ready_at"]:
                busy = sum(1 for x in alive if x["task_end"] is not None and not x.get("gone"))
                if self.queue and busy < self.max_workers:
                    self.queue.pop()
                    w["started"] = self.t
                    w["task_end"] = self.t + self.task_sec * self.rng.uniform(0.85, 1.15)
                else:
                    w["gone"] = True  # 沒工作或超過上限 → 關機
        self.worker_sec += dt * sum(1 for w in self.workers if not w.get("gone"))
        self.t += dt
        if not self.queue and all(w["task_end"] is None for w in self.workers if not w.get("gone")) \
                and len(self.done) == self.tasks and self.ended_at is None:
            self.ended_at = self.t

    def snapshot(self) -> dict:
        alive = [w for w in self.workers if not w.get("gone")]
        running = [w for w in alive if w["task_end"] is not None]
        active = sum(1 for w in alive if self.t >= w["ready_at"])
        return {
            "now": self.t, "max_workers": self.max_workers, "chunk_size": self.chunk,
            "terminal": self.ended_at is not None,
            "render": {"total": self.tasks, "done": len(self.done), "running": len(running),
                       "failed": 0, "remaining": len(self.queue), "durations": list(self.done),
                       "running_elapsed": [self.t - w["started"] for w in running]},
            "sessions": {"active": active, "worker_sec": self.worker_sec},
        }


def run(policy: dict, model: dict, tasks=120, chunk=1, true_task_sec=22.0, true_boot=280.0,
        seed=1, verbose=True) -> dict:
    job = FakeJob(tasks, chunk, true_task_sec, true_boot, seed)
    first = dara_core.decide(job.snapshot(), policy, model)
    job.set_max(first["n"])
    policy = dict(policy, last_change_ts=0.0)
    history = []
    while job.ended_at is None and job.t < 6 * 3600:
        if int(job.t) % 60 == 0:
            d = dara_core.decide(job.snapshot(), policy, model)
            if d["changed"]:
                job.set_max(d["n"])
                policy["last_change_ts"] = job.t
            history.append(d)
            if verbose and int(job.t) % 300 == 0:
                print(f"t={job.t / 60:5.1f}分 max={d['n']} active={d['active']} done={d['done']}/{d['total']}"
                      f" 預測完成={d['predicted_finish_ts'] / 60:5.1f}分 ${d['predicted_cost']:.3f} {d['risk'] or ''} {d['reason']}")
        job.step()
    price = float(dara_core.merged_model(model)["price_per_worker_hour"])
    res = {"finish_min": job.ended_at / 60 if job.ended_at else None,
           "worker_hours": job.worker_sec / 3600, "cost": job.worker_sec / 3600 * price,
           "max_n": max(h["n"] for h in history), "decisions": len(history)}
    if policy.get("deadline_ts"):
        res["met_deadline"] = bool(job.ended_at and job.ended_at <= policy["deadline_ts"])
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="deadline", choices=dara_core.MODES)
    ap.add_argument("--deadline-min", type=float, default=30)
    ap.add_argument("--budget", type=float, default=None)
    ap.add_argument("--fixed", type=int, default=4)
    ap.add_argument("--max-workers", type=int, default=4)
    ap.add_argument("--price", type=float, default=None, help="每台每小時價格（預設用 model.json 的）")
    ap.add_argument("--true-task-sec", type=float, default=None,
                    help="假 job 實際每個 task 幾秒（預設和模型一樣；設大一點可以測模型低估時 DARA 怎麼補救）")
    ap.add_argument("--true-boot", type=float, default=None, help="假 job 實際開機秒數（預設和模型一樣）")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    # 用擬合好的 dara/model.json（沒有就用預設值）
    p = Path(__file__).with_name("model.json")
    model = dara_core.merged_model(json.loads(p.read_text(encoding="utf-8")) if p.exists() else None)
    if a.price is not None:
        model["price_per_worker_hour"] = a.price
    task_sec = a.true_task_sec or (model["chunk_overhead_sec"] + model["sec_per_frame"])
    boot = a.true_boot or model["boot_sec"]
    print(f"模型 {model.get('version')}：每個 task {model['chunk_overhead_sec'] + model['sec_per_frame']:.1f} 秒、"
          f"開機 {model['boot_sec']:.0f} 秒；假 job 實際 {task_sec:.1f} 秒、開機 {boot:.0f} 秒")
    policy = {"mode": a.mode, "deadline_ts": a.deadline_min * 60, "budget_usd": a.budget,
              "min_workers": a.fixed if a.mode == "fixed" else 1,
              "max_workers": a.fixed if a.mode == "fixed" else a.max_workers, "fixed_workers": a.fixed}
    print(run(policy, model, true_task_sec=task_sec, true_boot=boot, seed=a.seed))


if __name__ == "__main__":
    main()
