"""DARA 的 DynamoDB 存取（單一資料表，pk + sk）。

  pk = "JOB#<jobId>", sk = "POLICY"        -> 這個 job 的 DARA 設定與最新狀態
  pk = "JOB#<jobId>", sk = "LOG#<epoch>"   -> 每分鐘一筆決策紀錄（30 天後自動刪除）
  pk = "MODEL",       sk = "CURRENT"       -> 目前使用的效能/成本模型
"""
from __future__ import annotations

import json
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key

LOG_TTL_DAYS = 30


def to_ddb(v):
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return Decimal(str(round(v, 6)))
    if isinstance(v, dict):
        return {k: to_ddb(x) for k, x in v.items() if x is not None}
    if isinstance(v, (list, tuple)):
        return [to_ddb(x) for x in v]
    return v


def from_ddb(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: from_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [from_ddb(x) for x in v]
    return v


class Store:
    def __init__(self, table_name: str, region: str | None = None, profile: str | None = None):
        session = boto3.Session(profile_name=profile or None, region_name=region or None)
        self.t = session.resource("dynamodb").Table(table_name)

    # ---------- policy ----------
    def put_policy(self, job_id: str, policy: dict) -> dict:
        item = {"pk": f"JOB#{job_id}", "sk": "POLICY", "job_id": job_id,
                "active": True, "created_ts": time.time(), **policy}
        self.t.put_item(Item=to_ddb(item))
        return item

    def get_policy(self, job_id: str) -> dict | None:
        r = self.t.get_item(Key={"pk": f"JOB#{job_id}", "sk": "POLICY"})
        return from_ddb(r["Item"]) if "Item" in r else None

    def update_policy(self, job_id: str, **fields) -> None:
        fields = {k: v for k, v in fields.items() if v is not None}
        if not fields:
            return
        names = {f"#{k}": k for k in fields}
        values = {f":{k}": to_ddb(v) for k, v in fields.items()}
        expr = "SET " + ", ".join(f"#{k} = :{k}" for k in fields)
        self.t.update_item(Key={"pk": f"JOB#{job_id}", "sk": "POLICY"},
                           UpdateExpression=expr, ExpressionAttributeNames=names,
                           ExpressionAttributeValues=values)

    def policies(self, active_only: bool = False) -> list[dict]:
        flt = Attr("sk").eq("POLICY")
        if active_only:
            flt = flt & Attr("active").eq(True)
        items, kwargs = [], {"FilterExpression": flt}
        while True:
            r = self.t.scan(**kwargs)
            items.extend(from_ddb(i) for i in r.get("Items", []))
            if "LastEvaluatedKey" not in r:
                return items
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    # ---------- decision log ----------
    def add_log(self, job_id: str, entry: dict) -> None:
        ts = entry.get("ts") or time.time()
        item = {"pk": f"JOB#{job_id}", "sk": f"LOG#{ts:.3f}", "ts": ts,
                "ttl": int(ts + LOG_TTL_DAYS * 86400), **entry}
        self.t.put_item(Item=to_ddb(item))

    def logs(self, job_id: str, limit: int = 500) -> list[dict]:
        items, kwargs = [], {
            "KeyConditionExpression": Key("pk").eq(f"JOB#{job_id}") & Key("sk").begins_with("LOG#"),
            "ScanIndexForward": True,
        }
        while True:
            r = self.t.query(**kwargs)
            items.extend(from_ddb(i) for i in r.get("Items", []))
            if "LastEvaluatedKey" not in r or len(items) >= limit:
                return items[-limit:]
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    # ---------- model ----------
    def get_model(self) -> dict | None:
        r = self.t.get_item(Key={"pk": "MODEL", "sk": "CURRENT"})
        if "Item" not in r:
            return None
        return json.loads(r["Item"]["json"])

    def put_model(self, model: dict) -> None:
        self.t.put_item(Item={"pk": "MODEL", "sk": "CURRENT", "json": json.dumps(model),
                              "updated_ts": to_ddb(time.time())})
