#!/usr/bin/env python3
"""按 CDT 公网累计流量管理一台 ECS。默认只读，只有 --apply 会改变状态。"""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import warnings

from aliyunsdkcore.client import AcsClient
from aliyunsdkcore.http.protocol_type import HTTPS
from aliyunsdkcore.request import CommonRequest
from aliyunsdkecs.request.v20140526 import (
    DescribeInstancesRequest, StartInstancesRequest, StopInstancesRequest,
)

CONFIG = Path("/etc/aliyun-ecs-traffic-guard/config.json")
GIB = 1024 ** 3
THRESHOLD = 180 * GIB


class GuardError(Exception):
    """可安全显示的诊断信息。"""


def safe_code(code):
    return str(code) if re.fullmatch(r"[A-Za-z0-9_.-]{1,90}", str(code)) else "unknown"


def call(client, request):
    request.set_protocol_type(HTTPS)
    request.set_accept_format("json")
    try:
        result = json.loads(client.do_action_with_exception(request))
    except Exception as exc:
        # SDK 异常可能带有签名请求和密钥标识，不输出原始异常。
        code = getattr(exc, "get_error_code", lambda: type(exc).__name__)()
        raise GuardError(f"{request.get_action_name()} 请求失败，错误码 {safe_code(code)}") from None
    if not isinstance(result, dict) or str(result.get("Success", True)).lower() != "true":
        raise GuardError(f"{request.get_action_name()} 返回异常")
    return result


def traffic_bytes(data):
    rows = data.get("TrafficDetails")
    if not isinstance(rows, list) or not rows:
        raise GuardError("CDT 未返回有效流量明细，请检查 CDT 开通情况及用量。")
    total = 0
    for row in rows:
        value = row.get("Traffic") if isinstance(row, dict) else None
        if not re.fullmatch(r"[0-9]{1,30}", str(value)):
            raise GuardError("CDT 明细中缺少有效的 Traffic 字节数。")
        total += int(value)
    return total


def one_instance(result, group, item, instance_id):
    container = result.get(group)
    rows = container.get(item) if isinstance(container, dict) else None
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or rows[0].get("InstanceId") != instance_id):
        raise GuardError(f"{group} 中未找到唯一匹配的实例，请核对地域、实例 ID 和权限。")
    return rows[0]


def run(client, instance_id, apply=False):
    req = CommonRequest(domain="cdt.aliyuncs.com", version="2021-08-13",
                        action_name="ListCdtInternetTraffic")
    req.set_method("POST")
    total = traffic_bytes(call(client, req))
    req = DescribeInstancesRequest.DescribeInstancesRequest()
    req.set_InstanceIds(json.dumps([instance_id]))
    status = one_instance(call(client, req), "Instances", "Instance", instance_id).get("Status")
    if status not in ("Running", "Stopped", "Starting", "Stopping", "Pending"):
        raise GuardError("ECS 状态缺失或未知，本次不做变更。")

    action = None
    if total >= THRESHOLD and status == "Running":
        action = "正常关机"
        req = StopInstancesRequest.StopInstancesRequest()
        req.set_ForceStop(False)
    elif total < THRESHOLD and status == "Stopped":
        action = "开机"
        req = StartInstancesRequest.StartInstancesRequest()

    print(f"CDT 合计 {total / GIB:.3f} GiB，阈值 {THRESHOLD // GIB} GiB，"
          f"实例 {instance_id} 当前 {status}，计划{action or '保持现状'}。", flush=True)
    if action and apply:
        req.set_InstanceIds([instance_id])
        req.set_BatchOptimization("SuccessFirst")
        result = one_instance(call(client, req), "InstanceResponses", "InstanceResponse", instance_id)
        if str(result.get("Code")) != "200":
            raise GuardError(f"{action}失败，错误码 {safe_code(result.get('Code'))}")
        print(f"已提交{action}请求，下次检查将重新获取状态。")


def execute(cfg, apply=False):
    client = AcsClient(cfg["ACCESS_KEY_ID"], cfg["ACCESS_KEY_SECRET"], cfg["REGION_ID"],
                       auto_retry=False, connect_timeout=5, timeout=10, verify=True, port=443)
    run(client, cfg["ECS_INSTANCE_ID"], apply)


def configure():
    if not sys.stdin.isatty():
        raise GuardError("请在交互式终端中配置。")
    warnings.simplefilter("error", getpass.GetPassWarning)
    old = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    cfg = {}
    print("仅回车可保留已有值。两项密钥输入时均不回显。")
    for key, label in [("ACCESS_KEY_ID", "AccessKey ID"), ("ACCESS_KEY_SECRET", "AccessKey Secret"),
                       ("REGION_ID", "地域 ID"), ("ECS_INSTANCE_ID", "ECS 实例 ID")]:
        previous = old.get(key, "cn-hongkong" if key == "REGION_ID" else "")
        hidden = key.startswith("ACCESS_KEY")
        hint = ("已设置" if hidden else previous) if previous else "必填"
        read = getpass.getpass if hidden else input
        while True:
            value = read(f"{label} [{hint}] > ").strip() or previous
            pattern = {"ECS_INSTANCE_ID": r"i-[A-Za-z0-9-]+", "REGION_ID": r"[a-z0-9-]+"}
            if re.fullmatch(pattern.get(key, r"[!-~]+"), value):
                cfg[key] = value
                break
            print("值为空或格式不正确，请重新输入。")
    print("正在只读检查 CDT 和 ECS，请核对流量及实例。")
    execute(cfg)
    print("启用后每分钟执行一次。低于阈值会启动手动关停的实例，达到阈值会正常关机。")
    if input("确认保存并允许自动开关机？[y/N] ").strip().lower() not in ("y", "yes"):
        raise GuardError("已取消，原配置未修改。")
    fd, name = tempfile.mkstemp(dir=CONFIG.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        tmp.replace(CONFIG)
    finally:
        tmp.unlink(missing_ok=True)
    print("已保存配置。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--configure", action="store_true", help="交互修改配置")
    mode.add_argument("--apply", action="store_true", help="按当前用量执行开关机")
    mode.add_argument("--check", action="store_true", help="只读检查（默认）")
    args = parser.parse_args()
    if args.configure:
        configure()
    else:
        folder = os.environ.get("CREDENTIALS_DIRECTORY")
        path = Path(folder) / CONFIG.name if folder else CONFIG
        execute(json.loads(path.read_text(encoding="utf-8")), args.apply)


if __name__ == "__main__":
    try:
        main()
    except GuardError as exc:
        sys.exit(str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit("操作中止。")
    except Exception as exc:
        sys.exit(f"执行失败，请检查配置、依赖和网络。错误类型 {type(exc).__name__}")
