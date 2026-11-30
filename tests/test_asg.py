"""CMF（customer-managed fleet）的 ASG 調整測試：用假的 Auto Scaling client，不需要 AWS。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AWS_DEFAULT_REGION", "ap-southeast-2")

from common.asg import Asg  # noqa: E402
from dara import controller  # noqa: E402

JOB = "job-" + "c" * 32
MODEL = {"sec_per_frame": 11.38, "chunk_overhead_sec": 4.96, "boot_sec": 94, "idle_tail_sec": 60,
         "price_per_worker_hour": 0.06, "efficiency": {"1": 1.0, "2": 0.99, "4": 0.925}}


class FakeAsc:
    def __init__(self, instances=(), desired=None, max_size=4):
        self.instances = {i: "InService" for i in instances}
        self.desired = len(self.instances) if desired is None else desired
        self.max = max_size
        self.calls = []

    def describe_auto_scaling_groups(self, AutoScalingGroupNames):
        return {"AutoScalingGroups": [{
            "DesiredCapacity": self.desired, "MaxSize": self.max,
            "Instances": [{"InstanceId": i, "LifecycleState": s} for i, s in self.instances.items()]}]}

    def update_auto_scaling_group(self, AutoScalingGroupName, MaxSize):
        self.max = MaxSize
        self.calls.append(("max", MaxSize))

    def set_desired_capacity(self, AutoScalingGroupName, DesiredCapacity, HonorCooldown):
        self.desired = DesiredCapacity
        self.calls.append(("desired", DesiredCapacity))

    def terminate_instance_in_auto_scaling_group(self, InstanceId, ShouldDecrementDesiredCapacity):
        assert ShouldDecrementDesiredCapacity, "一定要跟著減 desired，不然 ASG 會再開一台補回來"
        self.instances[InstanceId] = "Terminating"
        self.desired -= 1
        self.calls.append(("terminate", InstanceId))

    def terminated(self):
        return sorted(i for kind, i in self.calls if kind == "terminate")


def worker(iid, wid):
    return {"workerId": wid, "hostProperties": {"ec2InstanceArn": f"arn:aws:ec2:ap-southeast-2:1:instance/{iid}"}}


class TestReconcile(unittest.TestCase):
    def test_scale_up_raises_max(self):
        asc = FakeAsc(desired=0, max_size=0)
        out = Asg("g", client=asc).reconcile(4, [], set())
        self.assertEqual((asc.max, asc.desired), (4, 4))
        self.assertIn("desired 0 → 4", out["actions"][0])

    def test_scale_down_never_stops_busy_workers(self):
        asc = FakeAsc(["i1", "i2", "i3", "i4"])  # i4 還在開機、沒有 worker
        workers = [worker("i1", "w1"), worker("i2", "w2"), worker("i3", "w3")]
        Asg("g", client=asc).reconcile(2, workers, {"w1", "w2"})
        self.assertEqual(asc.terminated(), ["i3", "i4"])
        self.assertEqual(asc.desired, 2)

    def test_scale_down_waits_when_all_busy(self):
        asc = FakeAsc(["i1", "i2"])
        out = Asg("g", client=asc).reconcile(1, [worker("i1", "w1"), worker("i2", "w2")], {"w1", "w2"})
        self.assertEqual(asc.terminated(), [])
        self.assertEqual(asc.desired, 2)
        self.assertIn("在算圖", out["actions"][-1])

    def test_cancel_instances_not_launched_yet(self):
        asc = FakeAsc(["i1", "i2"], desired=4)  # 4 台只開出 2 台
        Asg("g", client=asc).reconcile(1, [worker("i1", "w1"), worker("i2", "w2")], {"w1", "w2"})
        self.assertEqual(asc.desired, 2)  # 只取消沒開出來的 2 台，正在算圖的不關
        self.assertEqual(asc.terminated(), [])

    def test_unknown_workers_only_scale_up(self):
        asc = FakeAsc(["i1", "i2", "i3"])
        Asg("g", client=asc).reconcile(1, None, set())
        self.assertEqual(asc.terminated(), [])


class FakeDl:
    def __init__(self, workers=(), busy=(), other_jobs=()):
        self.workers, self.busy, self.other_jobs = list(workers), set(busy), list(other_jobs)
        self.snap, self.max_calls = None, []

    def snapshot(self, job_id, now=None):
        return self.snap

    def set_max_workers(self, job_id, n):
        self.max_calls.append(n)

    def active_jobs(self):
        return self.other_jobs

    def fleet_workers(self, fleet_id):
        return self.workers

    def delete_stopped_workers(self, fleet_id, workers=None):
        gone = [w["workerId"] for w in (workers or self.workers) if w.get("status") == "STOPPED"]
        self.workers = [w for w in self.workers if w["workerId"] not in gone]
        return gone

    def busy_workers(self):
        return self.busy


class FakeStore:
    def __init__(self):
        self.log, self.updates = [], []

    def add_log(self, job_id, e):
        self.log.append(e)

    def update_policy(self, job_id, **f):
        self.updates.append(f)


def snapshot(remaining, running=0, done=0, terminal=False, max_workers=1, now=1000.0):
    return {"job_id": JOB, "now": now, "chunk_size": 1, "max_workers": max_workers,
            "terminal": terminal, "task_run_status": "SUCCEEDED" if terminal else "RUNNING", "ended_at": now,
            "render": {"total": 120, "done": done, "running": running, "failed": 0, "remaining": remaining,
                       "durations": [], "running_elapsed": []},
            "sessions": {"active": running, "worker_sec": 0.0}}


class TestController(unittest.TestCase):
    def setUp(self):
        os.environ["FLEET_ID"] = "fleet-x"
        self.policy = {"job_id": JOB, "mode": "time", "min_workers": 1, "max_workers": 4}

    def test_new_job_starts_machines(self):
        asc, dl, store = FakeAsc(desired=0, max_size=0), FakeDl(), FakeStore()
        dl.snap = snapshot(remaining=120)
        entry = controller.process_job(dl, store, self.policy, MODEL, now=1000.0, scaler=Asg("g", client=asc))
        self.assertEqual(entry["n"], 4)
        self.assertEqual(dl.max_calls, [4])
        self.assertEqual(asc.desired, 4)
        self.assertEqual(entry["asg"]["target"], 4)

    def test_last_tasks_stop_extra_machines(self):
        asc = FakeAsc(["i1", "i2", "i3", "i4"])
        dl = FakeDl([worker(f"i{k}", f"w{k}") for k in range(1, 5)], busy={"w1", "w2"})
        dl.snap = snapshot(remaining=0, running=2, done=118, max_workers=4)
        entry = controller.process_job(dl, FakeStore(), self.policy, MODEL, now=1000.0,
                                       scaler=Asg("g", client=asc))
        # 只剩 2 個 task 在跑、沒有新 task：DARA 降到 1 台，閒置的 i3/i4 先關，正在算圖的等做完
        self.assertEqual(entry["asg"]["target"], 1)
        self.assertEqual(asc.terminated(), ["i3", "i4"])
        self.assertIn("在算圖", entry["asg"]["actions"][-1])

    def test_job_end_stops_everything_unless_queue_busy(self):
        dl = FakeDl([worker("i1", "w1"), worker("i2", "w2")])
        dl.snap = snapshot(remaining=0, done=120, terminal=True, max_workers=4)
        asc = FakeAsc(["i1", "i2"])
        final = controller.process_job(dl, FakeStore(), self.policy, MODEL, scaler=Asg("g", client=asc))
        self.assertTrue(final["final"])
        self.assertEqual(asc.terminated(), ["i1", "i2"])
        # queue 裡還有別的 job 在跑：不關
        dl.other_jobs = [{"jobId": "job-" + "d" * 32, "taskRunStatus": "RUNNING"}]
        asc = FakeAsc(["i1", "i2"])
        controller.process_job(dl, FakeStore(), self.policy, MODEL, scaler=Asg("g", client=asc))
        self.assertEqual(asc.terminated(), [])

    def test_stopped_worker_records_are_cleaned_before_scaling(self):
        # 昨天關掉的 4 台留下 STOPPED 紀錄，會佔滿 fleet 的 4 個名額
        old = [dict(worker(f"old{k}", f"w-old{k}"), status="STOPPED") for k in range(4)]
        asc, dl = FakeAsc(desired=0, max_size=0), FakeDl(old)
        dl.snap = snapshot(remaining=120)
        entry = controller.process_job(dl, FakeStore(), self.policy, MODEL, now=1000.0,
                                       scaler=Asg("g", client=asc))
        self.assertEqual(dl.workers, [])
        self.assertEqual(asc.desired, 4)
        self.assertIn("清掉 4 筆", entry["asg"]["actions"][0])

    def test_asg_error_does_not_break_decision(self):
        class Broken:
            def reconcile(self, *a):
                raise RuntimeError("AccessDenied")
        dl = FakeDl()
        dl.snap = snapshot(remaining=120)
        entry = controller.process_job(dl, FakeStore(), self.policy, MODEL, now=1000.0, scaler=Broken())
        self.assertEqual(dl.max_calls, [4])
        self.assertIn("AccessDenied", entry["asg"]["error"])

    def test_no_asg_configured(self):
        dl = FakeDl()
        dl.snap = snapshot(remaining=120)
        entry = controller.process_job(dl, FakeStore(), self.policy, MODEL, now=1000.0)
        self.assertNotIn("asg", entry)


if __name__ == "__main__":
    unittest.main()
