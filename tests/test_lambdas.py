"""API / controller Lambda 的測試：用記憶體裡的假 Deadline 和假 DynamoDB，不需要 AWS。"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.update(TABLE_NAME="t", FARM_ID="farm-x", QUEUE_ID="queue-x", API_TOKEN="secret-token-123456",
                  AWS_DEFAULT_REGION="us-west-2")

from dara import api, controller  # noqa: E402
from dara.simulate import FakeJob  # noqa: E402

JOB = "job-" + "a" * 32


class FakeExceptions:
    class ResourceNotFoundException(Exception):
        pass


class FakeDeadline:
    def __init__(self):
        self.farm_id, self.queue_id = "farm-x", "queue-x"
        self.c = type("C", (), {"exceptions": FakeExceptions})()
        self.job = FakeJob(120, 1, 20, 200)
        self.t0 = time.time()
        self.calls = []

    def snapshot(self, job_id, now=None):
        if job_id != JOB:
            raise FakeExceptions.ResourceNotFoundException()
        s = self.job.snapshot()
        s["now"] = self.t0 + self.job.t
        s.update(job_id=JOB, name="DARA test", task_run_status="RUNNING", created_at=self.t0, ended_at=None)
        return s

    def set_max_workers(self, job_id, n):
        self.calls.append(n)
        self.job.set_max(n)

    def list_jobs(self, limit=30):
        return [{"jobId": JOB, "name": "DARA test", "taskRunStatus": "RUNNING",
                 "taskRunStatusCounts": {"SUCCEEDED": 3, "READY": 117}, "maxWorkerCount": 1}]


class FakeStore:
    def __init__(self):
        self.items, self.log = {}, []

    def put_policy(self, job_id, p):
        item = dict(p, job_id=job_id, active=True, created_ts=time.time())
        self.items[job_id] = item
        return item

    def get_policy(self, job_id):
        return self.items.get(job_id)

    def update_policy(self, job_id, **f):
        self.items.setdefault(job_id, {"job_id": job_id}).update({k: v for k, v in f.items() if v is not None})

    def policies(self, active_only=False):
        return [p for p in self.items.values() if p.get("active") or not active_only]

    def add_log(self, job_id, e):
        self.log.append(json.loads(json.dumps(e, default=str)))

    def logs(self, job_id, limit=500):
        return [dict(e) for e in self.log][-limit:]

    def get_model(self):
        return {"price_per_worker_hour": 0.2, "sec_per_frame": 20, "chunk_overhead_sec": 0, "boot_sec": 200}


def ev(method, path, body=None, token="secret-token-123456"):
    return {"requestContext": {"http": {"method": method}}, "rawPath": path,
            "headers": {"x-dara-token": token}, "body": json.dumps(body) if body else None}


class TestApi(unittest.TestCase):
    def setUp(self):
        self.dl, self.store = FakeDeadline(), FakeStore()
        api.Deadline = controller.Deadline = lambda *a, **k: self.dl
        api.Store = controller.Store = lambda *a, **k: self.store

    def call(self, *a, **k):
        r = api.handler(ev(*a, **k), None)
        return r["statusCode"], json.loads(r["body"])

    def test_auth(self):
        self.assertEqual(self.call("GET", "/jobs", token="wrong")[0], 401)
        self.assertEqual(self.call("GET", "/health", token="")[0], 200)

    def test_preflight_without_token(self):
        r = api.handler(ev("OPTIONS", "/jobs", token=""), None)
        self.assertEqual(r["statusCode"], 204)
        self.assertIn("x-dara-token", r["headers"]["access-control-allow-headers"])

    def test_list_and_detail(self):
        code, body = self.call("GET", "/jobs")
        self.assertEqual(code, 200)
        self.assertEqual(body["jobs"][0]["job_id"], JOB)
        code, body = self.call("GET", f"/jobs/{JOB}")
        self.assertEqual(code, 200)
        self.assertIn("prediction", body)

    def test_policy_applies_immediately_and_controller_runs(self):
        code, body = self.call("PUT", f"/jobs/{JOB}/policy", {"mode": "deadline", "deadline_min": 20, "max_workers": 8})
        self.assertEqual(code, 200, body)
        self.assertTrue(self.dl.calls, "應該立刻呼叫 UpdateJob")
        # 模擬 10 分鐘，每分鐘跑一次 controller
        for _ in range(10):
            for _ in range(60):
                self.dl.job.step()
            out = controller.handler({}, None)
            self.assertEqual(out["errors"], 0)
        code, body = self.call("GET", f"/jobs/{JOB}")
        self.assertGreater(len(body["logs"]), 5)
        self.assertTrue(body["policy"]["active"])

    def test_estimate_then_confirm(self):
        code, est = self.call("POST", f"/jobs/{JOB}/estimate", {"mode": "cost"})
        self.assertEqual(code, 200, est)
        self.assertEqual(est["other_mode"], "time")
        self.assertLessEqual(est["estimate"]["n"], est["other"]["n"])
        self.assertGreater(est["estimate"]["predicted_remaining_sec"], est["other"]["predicted_remaining_sec"])
        self.assertFalse(self.dl.calls, "估算不應該改任何設定")
        code, body = self.call("PUT", f"/jobs/{JOB}/policy", {"mode": "cost", "estimate": est["estimate"]})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["policy"]["mode"], "cost")
        self.assertEqual(body["policy"]["confirmed_estimate"]["n"], est["estimate"]["n"])
        self.assertEqual(self.dl.job.max_workers, est["estimate"]["n"])
        # 改成省時優先：worker 上限應該立刻被調高
        code, est2 = self.call("POST", f"/jobs/{JOB}/estimate", {"mode": "time"})
        code, body = self.call("PUT", f"/jobs/{JOB}/policy", {"mode": "time", "estimate": est2["estimate"]})
        self.assertEqual(self.dl.calls[-1], est2["estimate"]["n"])
        self.assertGreater(est2["estimate"]["n"], est["estimate"]["n"])

    def test_estimate_bad_mode(self):
        self.assertEqual(self.call("POST", f"/jobs/{JOB}/estimate", {"mode": "deadline"})[0], 400)

    def test_bad_policy(self):
        self.assertEqual(self.call("PUT", f"/jobs/{JOB}/policy", {"mode": "deadline"})[0], 400)
        self.assertEqual(self.call("PUT", f"/jobs/{JOB}/policy", {"mode": "nope"})[0], 400)

    def test_unknown_job_and_manual(self):
        self.assertEqual(self.call("GET", "/jobs/job-" + "b" * 32)[0], 404)
        code, _ = self.call("POST", f"/jobs/{JOB}/max-workers", {"n": 3})
        self.assertEqual(code, 200)
        self.assertEqual(self.dl.calls[-1], 3)


if __name__ == "__main__":
    unittest.main()
