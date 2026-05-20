"""
AWS tool katmanı.

Her fonksiyon boto3 ile tek bir AWS işini yapar ve JSON-serializable bir dict döner.
TOOL_SCHEMAS listesi LLM'e (Ollama) verilen tool tanımlarını içerir.
TOOL_REGISTRY ise tool_name -> python callable mapping'idir.

Güvenlik:
- IAM tool'ları sadece read-only.
- EC2 start/stop/terminate ve S3 delete destructive kabul edilir; safety.py üzerinden
  onay akışına girerler.
"""
from __future__ import annotations

import os
from typing import Any, Callable

import boto3
from botocore.exceptions import BotoCoreError, ClientError

REGION = os.getenv("AWS_REGION", "eu-central-1")


def _client(service: str):
    """boto3 client factory. AWS_PROFILE env var'ı varsa session ile kullanır."""
    profile = os.getenv("AWS_PROFILE")
    if profile:
        session = boto3.Session(profile_name=profile, region_name=REGION)
        return session.client(service)
    return boto3.client(service, region_name=REGION)


def _wrap(fn: Callable[..., Any]) -> Callable[..., dict]:
    """AWS hatalarını yakalayıp structured dict döndüren decorator."""

    def inner(**kwargs) -> dict:
        try:
            return {"ok": True, "data": fn(**kwargs)}
        except (BotoCoreError, ClientError) as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"unexpected: {e}"}

    inner.__name__ = fn.__name__
    return inner


# ---------------- EC2 ----------------

@_wrap
def ec2_list_instances(state: str | None = None) -> list[dict]:
    """EC2 instance'ları listele. state ile filtre: running|stopped|..."""
    ec2 = _client("ec2")
    filters = []
    if state:
        filters.append({"Name": "instance-state-name", "Values": [state]})
    resp = ec2.describe_instances(Filters=filters) if filters else ec2.describe_instances()
    out = []
    for res in resp.get("Reservations", []):
        for inst in res.get("Instances", []):
            name = next(
                (t["Value"] for t in inst.get("Tags", []) if t["Key"] == "Name"),
                "",
            )
            out.append(
                {
                    "InstanceId": inst["InstanceId"],
                    "Name": name,
                    "State": inst["State"]["Name"],
                    "Type": inst["InstanceType"],
                    "PublicIp": inst.get("PublicIpAddress"),
                    "PrivateIp": inst.get("PrivateIpAddress"),
                    "LaunchTime": inst["LaunchTime"].isoformat() if inst.get("LaunchTime") else None,
                }
            )
    return out


@_wrap
def ec2_start_instance(instance_id: str) -> dict:
    """EC2 instance'ı başlat. DESTRUCTIVE değil ama maliyet etkiler."""
    ec2 = _client("ec2")
    resp = ec2.start_instances(InstanceIds=[instance_id])
    return {"starting": [i["InstanceId"] for i in resp["StartingInstances"]]}


@_wrap
def ec2_stop_instance(instance_id: str) -> dict:
    """EC2 instance'ı durdur. DESTRUCTIVE (veri kaybına yol açabilir)."""
    ec2 = _client("ec2")
    resp = ec2.stop_instances(InstanceIds=[instance_id])
    return {"stopping": [i["InstanceId"] for i in resp["StoppingInstances"]]}


# ---------------- S3 ----------------

@_wrap
def s3_list_buckets() -> list[dict]:
    """Tüm S3 bucket'larını listele."""
    s3 = _client("s3")
    resp = s3.list_buckets()
    return [
        {"Name": b["Name"], "CreationDate": b["CreationDate"].isoformat()}
        for b in resp.get("Buckets", [])
    ]


@_wrap
def s3_list_objects(bucket: str, prefix: str = "", max_keys: int = 100) -> list[dict]:
    """Bucket içindeki dosyaları listele."""
    s3 = _client("s3")
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=max_keys)
    return [
        {
            "Key": o["Key"],
            "Size": o["Size"],
            "LastModified": o["LastModified"].isoformat(),
        }
        for o in resp.get("Contents", [])
    ]


@_wrap
def s3_delete_object(bucket: str, key: str) -> dict:
    """Bucket'tan dosya sil. DESTRUCTIVE."""
    s3 = _client("s3")
    s3.delete_object(Bucket=bucket, Key=key)
    return {"deleted": f"s3://{bucket}/{key}"}


@_wrap
def s3_presign_url(bucket: str, key: str, expires_in: int = 3600) -> dict:
    """Tek kullanımlık indirme URL'si üret."""
    s3 = _client("s3")
    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=expires_in
    )
    return {"url": url, "expires_in": expires_in}


# ---------------- IAM (read-only) ----------------

@_wrap
def iam_list_users() -> list[dict]:
    iam = _client("iam")
    resp = iam.list_users()
    return [
        {
            "UserName": u["UserName"],
            "UserId": u["UserId"],
            "CreateDate": u["CreateDate"].isoformat(),
        }
        for u in resp.get("Users", [])
    ]


@_wrap
def iam_list_roles() -> list[dict]:
    iam = _client("iam")
    resp = iam.list_roles()
    return [
        {
            "RoleName": r["RoleName"],
            "Arn": r["Arn"],
            "CreateDate": r["CreateDate"].isoformat(),
        }
        for r in resp.get("Roles", [])
    ]


@_wrap
def iam_get_user_policies(user_name: str) -> dict:
    iam = _client("iam")
    attached = iam.list_attached_user_policies(UserName=user_name)
    inline = iam.list_user_policies(UserName=user_name)
    return {
        "AttachedPolicies": [
            {"PolicyName": p["PolicyName"], "PolicyArn": p["PolicyArn"]}
            for p in attached.get("AttachedPolicies", [])
        ],
        "InlinePolicies": inline.get("PolicyNames", []),
    }


# ---------------- Lambda ----------------

@_wrap
def lambda_list_functions(max_items: int = 50) -> list[dict]:
    """Hesaptaki Lambda fonksiyonlarını listele."""
    lmb = _client("lambda")
    resp = lmb.list_functions(MaxItems=max_items)
    return [
        {
            "FunctionName": f["FunctionName"],
            "Runtime": f.get("Runtime"),
            "MemorySize": f.get("MemorySize"),
            "Timeout": f.get("Timeout"),
            "LastModified": f.get("LastModified"),
            "Arn": f["FunctionArn"],
        }
        for f in resp.get("Functions", [])
    ]


@_wrap
def lambda_invoke(function_name: str, payload_json: str = "{}") -> dict:
    """Lambda fonksiyonunu senkron çalıştır. payload_json bir JSON string olmalı."""
    import base64
    import json as _json

    lmb = _client("lambda")
    resp = lmb.invoke(
        FunctionName=function_name,
        InvocationType="RequestResponse",
        LogType="Tail",  # Son 4KB log'u response'a koyar
        Payload=payload_json.encode("utf-8"),
    )
    body = resp["Payload"].read().decode("utf-8", errors="replace")
    tail = ""
    if resp.get("LogResult"):
        tail = base64.b64decode(resp["LogResult"]).decode("utf-8", errors="replace")
    parsed: Any
    try:
        parsed = _json.loads(body)
    except Exception:
        parsed = body
    return {
        "StatusCode": resp.get("StatusCode"),
        "FunctionError": resp.get("FunctionError"),
        "Response": parsed,
        "LogTail": tail,
    }


# ---------------- CloudWatch Logs ----------------

@_wrap
def logs_tail_lambda(function_name: str, minutes: int = 30, limit: int = 50) -> dict:
    """Son N dakikadaki Lambda log satırlarını getir."""
    import time

    logs = _client("logs")
    group = f"/aws/lambda/{function_name}"
    start_ms = int((time.time() - minutes * 60) * 1000)
    resp = logs.filter_log_events(
        logGroupName=group,
        startTime=start_ms,
        limit=limit,
    )
    events = [
        {
            "timestamp": e["timestamp"],
            "message": e["message"].rstrip(),
        }
        for e in resp.get("events", [])
    ]
    return {"logGroup": group, "count": len(events), "events": events}


@_wrap
def logs_search(log_group: str, pattern: str, minutes: int = 60, limit: int = 50) -> dict:
    """CloudWatch Logs Insights'ın basit versiyonu: pattern ile son N dk'da filtre."""
    import time

    logs = _client("logs")
    start_ms = int((time.time() - minutes * 60) * 1000)
    resp = logs.filter_log_events(
        logGroupName=log_group,
        startTime=start_ms,
        filterPattern=pattern,
        limit=limit,
    )
    events = [
        {"timestamp": e["timestamp"], "message": e["message"].rstrip()}
        for e in resp.get("events", [])
    ]
    return {"logGroup": log_group, "pattern": pattern, "count": len(events), "events": events}


# ---------------- Kendra (Enterprise Search / RAG) ----------------

# Kendra çağrıları, kullanıcının hesabında index olup olmadığını ÖNCEDEN bilemez.
# Index yoksa _wrap içindeki try/except yakalar, {"ok": false, "error": "..."} döner.
# Yani "demo modunda" güvenle çağrılabilir; hata kullanıcıya net bir şekilde iletilir.

KENDRA_REGION = os.getenv("KENDRA_REGION", os.getenv("AWS_REGION", "us-east-1"))


def _kendra():
    """Kendra client'ı. Region'ı KENDRA_REGION env var'ından okur (default: AWS_REGION)."""
    profile = os.getenv("AWS_PROFILE")
    if profile:
        session = boto3.Session(profile_name=profile, region_name=KENDRA_REGION)
        return session.client("kendra")
    return boto3.client("kendra", region_name=KENDRA_REGION)


@_wrap
def kendra_list_indices() -> list[dict]:
    """Hesaptaki Kendra index'lerini listele."""
    k = _kendra()
    resp = k.list_indices()
    return [
        {
            "Id": i["Id"],
            "Name": i["Name"],
            "Edition": i.get("Edition"),
            "Status": i.get("Status"),
            "CreatedAt": i["CreatedAt"].isoformat() if i.get("CreatedAt") else None,
        }
        for i in resp.get("IndexConfigurationSummaryItems", [])
    ]


@_wrap
def kendra_describe_index(index_id: str) -> dict:
    """Bir Kendra index'inin detaylarını döndür (capacity, edition, durum)."""
    k = _kendra()
    resp = k.describe_index(Id=index_id)
    return {
        "Id": resp["Id"],
        "Name": resp["Name"],
        "Edition": resp.get("Edition"),
        "Status": resp.get("Status"),
        "RoleArn": resp.get("RoleArn"),
        "DocumentMetadataConfigurations": [
            c["Name"] for c in resp.get("DocumentMetadataConfigurations", [])
        ],
        "IndexStatistics": resp.get("IndexStatistics"),
    }


@_wrap
def kendra_list_data_sources(index_id: str) -> list[dict]:
    """Index'in veri kaynaklarını listele (S3, web, SharePoint vs)."""
    k = _kendra()
    resp = k.list_data_sources(IndexId=index_id)
    return [
        {
            "Id": d["Id"],
            "Name": d["Name"],
            "Type": d.get("Type"),
            "Status": d.get("Status"),
            "CreatedAt": d["CreatedAt"].isoformat() if d.get("CreatedAt") else None,
        }
        for d in resp.get("SummaryItems", [])
    ]


@_wrap
def kendra_query(index_id: str, query_text: str, top_k: int = 10) -> dict:
    """
    Kendra'ya doğal dilde sorgu at (klasik Query API).
    FAQ, Document Excerpt ve Document Answer sonuçlarını birleşik döner.
    """
    k = _kendra()
    resp = k.query(
        IndexId=index_id,
        QueryText=query_text,
        PageSize=top_k,
    )
    results = []
    for item in resp.get("ResultItems", []):
        results.append(
            {
                "Type": item.get("Type"),  # ANSWER | QUESTION_ANSWER | DOCUMENT
                "DocumentTitle": (item.get("DocumentTitle") or {}).get("Text"),
                "DocumentURI": item.get("DocumentURI"),
                "Excerpt": (item.get("DocumentExcerpt") or {}).get("Text"),
                "ScoreConfidence": (item.get("ScoreAttributes") or {}).get("ScoreConfidence"),
            }
        )
    return {
        "QueryId": resp.get("QueryId"),
        "TotalNumberOfResults": resp.get("TotalNumberOfResults"),
        "Results": results,
    }


@_wrap
def kendra_retrieve(index_id: str, query_text: str, top_k: int = 5) -> dict:
    """
    Kendra Retrieve API: RAG için optimize, uzun passage'lar (300 token'a kadar) döner.
    LLM'e context vermek için Query'den daha uygundur.
    """
    k = _kendra()
    resp = k.retrieve(
        IndexId=index_id,
        QueryText=query_text,
        PageSize=top_k,
    )
    passages = []
    for item in resp.get("ResultItems", []):
        passages.append(
            {
                "Id": item.get("Id"),
                "DocumentTitle": item.get("DocumentTitle"),
                "DocumentURI": item.get("DocumentURI"),
                "Content": item.get("Content"),
                "ScoreConfidence": (item.get("ScoreAttributes") or {}).get("ScoreConfidence"),
            }
        )
    return {
        "QueryId": resp.get("QueryId"),
        "Passages": passages,
    }


@_wrap
def kendra_start_sync(index_id: str, data_source_id: str) -> dict:
    """
    Veri kaynağı için sync job başlat. DESTRUCTIVE değil ama ek MALİYET üretir
    (her sync sorgu başına ücretlendirilir). Onay akışına alıyoruz.
    """
    k = _kendra()
    resp = k.start_data_source_sync_job(Id=data_source_id, IndexId=index_id)
    return {"ExecutionId": resp.get("ExecutionId")}


# ---------------- Cost Explorer ----------------

@_wrap
def cost_summary(days: int = 30, granularity: str = "MONTHLY") -> dict:
    """Son N gün için servis bazında maliyet özeti ($)."""
    from datetime import date, timedelta

    ce = boto3.client("ce", region_name="us-east-1")  # CE yalnızca us-east-1'de
    end = date.today()
    start = end - timedelta(days=days)
    resp = ce.get_cost_and_usage(
        TimePeriod={"Start": start.isoformat(), "End": end.isoformat()},
        Granularity=granularity,
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    out = []
    for period in resp.get("ResultsByTime", []):
        for group in period.get("Groups", []):
            amt = group["Metrics"]["UnblendedCost"]["Amount"]
            if float(amt) == 0:
                continue
            out.append(
                {
                    "period_start": period["TimePeriod"]["Start"],
                    "service": group["Keys"][0],
                    "amount_usd": round(float(amt), 2),
                }
            )
    out.sort(key=lambda r: r["amount_usd"], reverse=True)
    total = round(sum(r["amount_usd"] for r in out), 2)
    return {"total_usd": total, "breakdown": out[:25]}


# ---------------- Registry ----------------

# LLM'e (Ollama) verilecek tool şemaları. OpenAI/Ollama function-calling formatı.
TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "ec2_list_instances",
            "description": "List EC2 instances, optionally filtered by state (running, stopped, pending, etc).",
            "parameters": {
                "type": "object",
                "properties": {
                    "state": {
                        "type": "string",
                        "description": "Filter by state (running|stopped|pending|terminated). Optional.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ec2_start_instance",
            "description": "Start a stopped EC2 instance by its InstanceId.",
            "parameters": {
                "type": "object",
                "properties": {"instance_id": {"type": "string"}},
                "required": ["instance_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ec2_stop_instance",
            "description": "Stop a running EC2 instance by its InstanceId. Destructive - requires user confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"instance_id": {"type": "string"}},
                "required": ["instance_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "s3_list_buckets",
            "description": "List all S3 buckets in the account.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "s3_list_objects",
            "description": "List objects inside an S3 bucket, optionally filtered by key prefix.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {"type": "string"},
                    "prefix": {"type": "string"},
                    "max_keys": {"type": "integer"},
                },
                "required": ["bucket"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "s3_delete_object",
            "description": "Delete an object from an S3 bucket. Destructive - requires user confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {"type": "string"},
                    "key": {"type": "string"},
                },
                "required": ["bucket", "key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "s3_presign_url",
            "description": "Generate a presigned GET URL for an S3 object.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {"type": "string"},
                    "key": {"type": "string"},
                    "expires_in": {"type": "integer"},
                },
                "required": ["bucket", "key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "iam_list_users",
            "description": "List all IAM users in the account (read-only).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "iam_list_roles",
            "description": "List all IAM roles in the account (read-only).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "iam_get_user_policies",
            "description": "Return attached and inline policies for a given IAM user (read-only).",
            "parameters": {
                "type": "object",
                "properties": {"user_name": {"type": "string"}},
                "required": ["user_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lambda_list_functions",
            "description": "List AWS Lambda functions in the account.",
            "parameters": {
                "type": "object",
                "properties": {"max_items": {"type": "integer"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lambda_invoke",
            "description": "Invoke a Lambda function synchronously and return its response plus the log tail.",
            "parameters": {
                "type": "object",
                "properties": {
                    "function_name": {"type": "string"},
                    "payload_json": {
                        "type": "string",
                        "description": "JSON-encoded payload string. Use '{}' when none needed.",
                    },
                },
                "required": ["function_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "logs_tail_lambda",
            "description": "Fetch recent log events from a Lambda's CloudWatch log group. Use to debug Lambda errors.",
            "parameters": {
                "type": "object",
                "properties": {
                    "function_name": {"type": "string"},
                    "minutes": {"type": "integer", "description": "Lookback window. Default 30."},
                    "limit": {"type": "integer"},
                },
                "required": ["function_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "logs_search",
            "description": "Filter CloudWatch Logs by pattern across a log group (e.g. 'ERROR' or '?Exception ?Timeout').",
            "parameters": {
                "type": "object",
                "properties": {
                    "log_group": {"type": "string"},
                    "pattern": {"type": "string"},
                    "minutes": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["log_group", "pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cost_summary",
            "description": "Summarize AWS spend ($) for the last N days, grouped by service. Uses Cost Explorer (us-east-1).",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Lookback window. Default 30."},
                    "granularity": {
                        "type": "string",
                        "description": "DAILY | MONTHLY. Default MONTHLY.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_list_indices",
            "description": "List all Amazon Kendra indices in the configured region.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_describe_index",
            "description": "Get full details of a Kendra index (status, capacity, edition).",
            "parameters": {
                "type": "object",
                "properties": {"index_id": {"type": "string"}},
                "required": ["index_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_list_data_sources",
            "description": "List data sources attached to a Kendra index (S3, web, etc).",
            "parameters": {
                "type": "object",
                "properties": {"index_id": {"type": "string"}},
                "required": ["index_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_query",
            "description": "Run a natural-language search query against a Kendra index (Query API: returns Answer/FAQ/Document hits).",
            "parameters": {
                "type": "object",
                "properties": {
                    "index_id": {"type": "string"},
                    "query_text": {"type": "string"},
                    "top_k": {"type": "integer", "description": "Number of results. Default 10."},
                },
                "required": ["index_id", "query_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_retrieve",
            "description": "Retrieve long passages from a Kendra index for RAG use cases. Prefer this over kendra_query when feeding context to an LLM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "index_id": {"type": "string"},
                    "query_text": {"type": "string"},
                    "top_k": {"type": "integer", "description": "Number of passages. Default 5."},
                },
                "required": ["index_id", "query_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kendra_start_sync",
            "description": "Start a sync job for a Kendra data source. Costs apply per sync; requires user confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "index_id": {"type": "string"},
                    "data_source_id": {"type": "string"},
                },
                "required": ["index_id", "data_source_id"],
            },
        },
    },
]

TOOL_REGISTRY: dict[str, Callable[..., dict]] = {
    "ec2_list_instances": ec2_list_instances,
    "ec2_start_instance": ec2_start_instance,
    "ec2_stop_instance": ec2_stop_instance,
    "s3_list_buckets": s3_list_buckets,
    "s3_list_objects": s3_list_objects,
    "s3_delete_object": s3_delete_object,
    "s3_presign_url": s3_presign_url,
    "iam_list_users": iam_list_users,
    "iam_list_roles": iam_list_roles,
    "iam_get_user_policies": iam_get_user_policies,
    "lambda_list_functions": lambda_list_functions,
    "lambda_invoke": lambda_invoke,
    "logs_tail_lambda": logs_tail_lambda,
    "logs_search": logs_search,
    "cost_summary": cost_summary,
    "kendra_list_indices": kendra_list_indices,
    "kendra_describe_index": kendra_describe_index,
    "kendra_list_data_sources": kendra_list_data_sources,
    "kendra_query": kendra_query,
    "kendra_retrieve": kendra_retrieve,
    "kendra_start_sync": kendra_start_sync,
}

# Destructive action'lar - safety.py bu listeye bakar.
# kendra_start_sync teknik olarak destructive değil (silmiyor) ama her sync EK MALİYET
# üretir; bu yüzden onay akışına alıyoruz.
DESTRUCTIVE_TOOLS: set[str] = {
    "ec2_stop_instance",
    "s3_delete_object",
    "kendra_start_sync",
}
