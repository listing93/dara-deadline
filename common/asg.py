"""Customer-managed fleet（CMF）：worker 是 EC2 Auto Scaling group（ASG）開的機器。

在 CMF 上只改 job 的 maxWorkerCount，不會多開或關掉任何機器，所以 DARA 每次決定台數後還要調整 ASG：
  - 要加台數：把 desired 調到目標台數（MaxSize 不夠時一起調高）。新機器開機後約 1.5 分鐘開始接 task。
  - 要減台數：不直接調低 desired，因為 ASG 自己挑機器關，可能關到正在算圖的那台。
    只關「還在開機、還沒註冊成 worker」或「沒有開著 session」的機器，每關一台 desired 跟著減 1。
    正在算圖的機器等它做完手上的 task、session 結束後，下一分鐘再關。
"""
from __future__ import annotations

import boto3

GONE_PREFIXES = ("Terminat", "Detach")  # 已經在關機或被移出 group 的機器不算


class Asg:
    def __init__(self, name: str, region: str | None = None, profile: str | None = None, client=None):
        self.name = name
        self.c = client or boto3.Session(profile_name=profile or None,
                                         region_name=region or None).client("autoscaling")

    def group(self) -> dict:
        return self.c.describe_auto_scaling_groups(AutoScalingGroupNames=[self.name])["AutoScalingGroups"][0]

    def reconcile(self, target: int, workers: list[dict] | None, busy_worker_ids: set[str]) -> dict:
        """讓 ASG 往 target 台前進，回傳這次做了什麼（寫進決策 log）。

        workers：Deadline ListWorkers 的結果，用 hostProperties.ec2InstanceArn 對應到 EC2 機器。
                 None 表示不知道哪台機器是哪個 worker，這時只開機、不關機（避免關到正在算圖的機器）。
        busy_worker_ids：目前有開著 session 的 worker，不能關。
        """
        target = max(0, int(target))
        g = self.group()
        live = [i["InstanceId"] for i in g["Instances"] if not i["LifecycleState"].startswith(GONE_PREFIXES)]
        desired, actions = int(g["DesiredCapacity"]), []

        if target > desired:
            if target > int(g["MaxSize"]):
                self.c.update_auto_scaling_group(AutoScalingGroupName=self.name, MaxSize=target)
            self.c.set_desired_capacity(AutoScalingGroupName=self.name, DesiredCapacity=target,
                                        HonorCooldown=False)
            actions.append(f"開機器：desired {desired} → {target}")
        else:
            # desired 比現有機器多，代表有機器還沒開出來；把 desired 降到現有台數不會關到任何一台
            floor = max(target, len(live))
            if desired > floor:
                self.c.set_desired_capacity(AutoScalingGroupName=self.name, DesiredCapacity=floor,
                                            HonorCooldown=False)
                actions.append(f"取消還沒開出來的機器：desired {desired} → {floor}")
            extra = len(live) - target
            if extra > 0 and workers is None:
                actions.append(f"多了 {extra} 台，但沒設定 FLEET_ID，不知道哪台閒置，先不關")
            elif extra > 0:
                worker_of = {}
                for w in workers:
                    arn = (w.get("hostProperties") or {}).get("ec2InstanceArn") or ""
                    if arn:
                        worker_of[arn.rsplit("/", 1)[-1]] = w.get("workerId")
                booting = [i for i in live if i not in worker_of]
                idle = [i for i in live if i in worker_of and worker_of[i] not in busy_worker_ids]
                for iid in (booting + idle)[:extra]:
                    self.c.terminate_instance_in_auto_scaling_group(InstanceId=iid,
                                                                    ShouldDecrementDesiredCapacity=True)
                    actions.append(f"關掉閒置機器 {iid}")
                left = extra - min(extra, len(booting) + len(idle))
                if left:
                    actions.append(f"還有 {left} 台多出來的機器在算圖，等做完手上的 task 再關")
        return {"target": target, "live": len(live), "desired": desired, "actions": actions}
