#!/usr/bin/env python3
"""在不记录密钥和模型正文的前提下，检测 OpenAI 兼容供应商。"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def build_url(base_url: str, target: str) -> str:
    if target.startswith(("https://", "http://")):
        return target
    return f"{base_url.rstrip('/')}/{target.lstrip('/')}"


def error_message(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        value = error.get("message") or error.get("code")
        return str(value)[:300] if value is not None else None
    value = payload.get("message") or payload.get("detail")
    return str(value)[:300] if value is not None else None


def classify(status: int, message: str | None, timed_out: bool = False) -> str:
    if timed_out:
        return "超时"
    if status == 0:
        return "连接失败"
    if status == 400:
        return "请求或协议错误"
    if status == 401:
        return "密钥或权限错误"
    if status == 403:
        return "余额、分组或风控限制"
    if status == 429:
        return "限流"
    if 500 <= status <= 599:
        return "上游或网关错误"
    if 200 <= status <= 299:
        return "成功"
    return message or "未知错误"


def request_json(
    url: str,
    method: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None,
    timeout: float,
    context: ssl.SSLContext,
    expect_stream: bool = False,
) -> dict[str, Any]:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {"Accept": "application/json", **headers}
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=request_headers, method=method)
    started = time.monotonic()
    status = 0
    response_headers: dict[str, str] = {}
    raw_body = b""
    timed_out = False
    try:
        with urlopen(request, timeout=timeout, context=context) as response:
            status = response.getcode()
            response_headers = dict(response.headers.items())
            raw_body = response.read(4096 if expect_stream else 1024 * 1024)
    except HTTPError as exc:
        status = exc.code
        response_headers = dict(exc.headers.items()) if exc.headers else {}
        raw_body = exc.read(1024 * 1024)
    except TimeoutError:
        timed_out = True
    except URLError as exc:
        timed_out = "timed out" in str(exc.reason).lower()
        raw_body = str(exc.reason).encode("utf-8", "replace")
    except OSError as exc:
        timed_out = "timed out" in str(exc).lower()
        raw_body = str(exc).encode("utf-8", "replace")

    elapsed = round(time.monotonic() - started, 3)
    text = raw_body.decode("utf-8", "replace")
    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    message = error_message(parsed) or (text[:300] if status == 0 else None)
    return {
        "http": status,
        "耗时秒": elapsed,
        "成功": 200 <= status <= 299,
        "错误类别": classify(status, message, timed_out),
        "错误信息": message,
        "返回模型": parsed.get("model") if isinstance(parsed, dict) else None,
        "内容类型": response_headers.get("Content-Type"),
        "是否事件流": "text/event-stream" in response_headers.get("Content-Type", ""),
        "原始数据": parsed,
    }


def compact_catalog(payload: Any) -> dict[str, Any]:
    source = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(source, list):
        return {"数量": 0, "模型": []}
    models = []
    for item in source:
        if isinstance(item, str):
            models.append(item)
        elif isinstance(item, dict):
            platforms = item.get("platforms")
            if isinstance(platforms, list):
                for platform in platforms:
                    if not isinstance(platform, dict):
                        continue
                    supported_models = platform.get("supported_models", [])
                    for supported_model in supported_models:
                        if not isinstance(supported_model, dict):
                            continue
                        model_name = supported_model.get("name") or supported_model.get("id")
                        if model_name is not None:
                            models.append(str(model_name))
            else:
                model_name = item.get("id") or item.get("model") or item.get("model_name") or item.get("name")
                if model_name is not None:
                    models.append(str(model_name))
    return {"数量": len(models), "模型": sorted(set(models))}


def compact_pricing(payload: Any) -> list[dict[str, Any]]:
    source = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(source, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in source:
        if not isinstance(item, dict):
            continue
        platforms = item.get("platforms")
        if isinstance(platforms, list):
            for platform in platforms:
                if not isinstance(platform, dict):
                    continue
                platform_name = platform.get("platform")
                for supported_model in platform.get("supported_models", []):
                    if not isinstance(supported_model, dict):
                        continue
                    pricing = supported_model.get("pricing")
                    if isinstance(pricing, dict):
                        rows.append({
                            "模型": str(supported_model.get("name") or supported_model.get("id") or "未知模型"),
                            "平台": platform_name,
                            **pricing,
                        })
            continue
        model = item.get("model_name") or item.get("model") or item.get("id") or item.get("name")
        price_fields = {
            key: item[key]
            for key in (
                "model_price",
                "input_price",
                "output_price",
                "cache_write_price",
                "cache_read_price",
                "per_request_price",
                "quota_type",
                "billing_mode",
                "supported_endpoint_types",
            )
            if key in item
        }
        if model is not None and price_fields:
            rows.append({"模型": str(model), **price_fields})
    return rows


def safe_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in result.items()
        if key not in {"原始数据"}
    }


def chat_payload(model: str, stream: bool = False, tools: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "OK"}],
        "max_tokens": 16,
        "temperature": 0,
    }
    if stream:
        payload["stream"] = True
    if tools:
        payload["messages"] = [{"role": "user", "content": "请调用 health_check 工具。"}]
        payload["tools"] = [{
            "type": "function",
            "function": {
                "name": "health_check",
                "description": "返回健康状态。",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            },
        }]
        payload["tool_choice"] = {"type": "function", "function": {"name": "health_check"}}
    return payload


def make_context(insecure: bool) -> ssl.SSLContext:
    return ssl._create_unverified_context() if insecure else ssl.create_default_context()


def main() -> int:
    parser = argparse.ArgumentParser(description="检测 OpenAI 兼容模型供应商，默认只读且不产生模型调用费用。")
    parser.add_argument("--base-url", required=True, help="供应商基础地址，例如 https://example.com")
    parser.add_argument("--api-key-env", help="保存 API 密钥的环境变量名")
    parser.add_argument("--models-path", default="/v1/models", help="模型目录相对路径")
    parser.add_argument("--pricing-url", action="append", default=[], help="定价接口相对路径或完整地址，可重复")
    parser.add_argument("--skip-models", action="store_true", help="跳过模型目录查询")
    parser.add_argument("--probe-model", action="append", default=[], help="明确授权后要测试的模型，可重复")
    parser.add_argument("--rounds", type=int, default=3, help="每个模型最多测试次数，默认 3")
    parser.add_argument("--allow-paid-probes", action="store_true", help="允许发送可能产生费用的推理请求")
    parser.add_argument("--continue-after-failure", action="store_true", help="某轮失败后继续后续付费测试")
    parser.add_argument("--test-sse", action="store_true", help="验证服务器发送事件流")
    parser.add_argument("--test-tools", action="store_true", help="验证函数工具调用")
    parser.add_argument("--test-responses", action="store_true", help="验证 Responses 接口")
    parser.add_argument("--test-anthropic-messages", action="store_true", help="验证 Anthropic Messages 接口")
    parser.add_argument("--timeout", type=float, default=60, help="单请求超时秒数")
    parser.add_argument("--insecure", action="store_true", help="仅在供应商 TLS 配置异常时忽略证书校验")
    parser.add_argument("--output", help="将不含密钥的 JSON 报告写入指定路径")
    args = parser.parse_args()

    if args.rounds < 1:
        parser.error("--rounds 必须大于 0")
    if args.probe_model and not args.allow_paid_probes:
        parser.error("模型短测可能计费，必须显式提供 --allow-paid-probes")
    if (args.test_sse or args.test_tools or args.test_responses or args.test_anthropic_messages) and not args.probe_model:
        parser.error("协议测试需要至少一个 --probe-model")

    api_key = os.getenv(args.api_key_env, "") if args.api_key_env else ""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    context = make_context(args.insecure)
    report: dict[str, Any] = {
        "生成时间": datetime.now(timezone.utc).astimezone().isoformat(),
        "供应商": urlparse(args.base_url).netloc or args.base_url,
        "密钥来源": f"环境变量 {args.api_key_env}" if args.api_key_env else "未提供",
        "只读检查": {},
        "价格记录": [],
        "付费短测": [],
        "协议测试": [],
    }

    if not args.skip_models:
        result = request_json(
            build_url(args.base_url, args.models_path), "GET", headers, None, args.timeout, context
        )
        report["只读检查"]["模型目录"] = safe_result(result)
        report["模型目录"] = compact_catalog(result["原始数据"]) if result["成功"] else {"数量": 0, "模型": []}

    for pricing_url in args.pricing_url:
        result = request_json(build_url(args.base_url, pricing_url), "GET", headers, None, args.timeout, context)
        report["只读检查"][f"定价 {pricing_url}"] = safe_result(result)
        report["价格记录"].extend(compact_pricing(result["原始数据"]))

    for model in args.probe_model:
        passed = True
        for round_number in range(1, args.rounds + 1):
            result = request_json(
                build_url(args.base_url, "/v1/chat/completions"),
                "POST",
                headers,
                chat_payload(model),
                args.timeout,
                context,
            )
            report["付费短测"].append({"模型": model, "轮次": round_number, **safe_result(result)})
            if not result["成功"]:
                passed = False
                if not args.continue_after_failure:
                    break
        if not passed:
            continue

        protocol_checks = [
            ("事件流", args.test_sse),
            ("函数工具", args.test_tools),
            ("Responses", args.test_responses),
            ("Anthropic Messages", args.test_anthropic_messages),
        ]
        for check_name, enabled in protocol_checks:
            if not enabled:
                continue
            if check_name == "事件流":
                endpoint = "/v1/chat/completions"
                protocol_headers = headers
                payload = chat_payload(model, stream=True)
                expect_stream = True
            elif check_name == "函数工具":
                endpoint = "/v1/chat/completions"
                protocol_headers = headers
                payload = chat_payload(model, tools=True)
                expect_stream = False
            elif check_name == "Responses":
                endpoint = "/v1/responses"
                protocol_headers = headers
                payload = {"model": model, "input": "OK", "max_output_tokens": 16}
                expect_stream = False
            else:
                endpoint = "/v1/messages"
                protocol_headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
                payload = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "OK"}]}
                expect_stream = False
            result = request_json(
                build_url(args.base_url, endpoint), "POST", protocol_headers, payload, args.timeout, context, expect_stream
            )
            report["协议测试"].append({"模型": model, "项目": check_name, **safe_result(result)})

    if args.output:
        with open(args.output, "w", encoding="utf-8") as output_file:
            json.dump(report, output_file, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
