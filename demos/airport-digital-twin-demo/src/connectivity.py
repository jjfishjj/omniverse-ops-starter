from __future__ import annotations

import json
import os
import socket
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from config_generator import validate_config


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _allowed_hosts():
    return {item.strip().lower() for item in os.getenv("AIRPORT_CONNECTIVITY_ALLOWED_HOSTS", "").split(",") if item.strip()}


def _is_placeholder(value):
    compact = value.replace("-", "")
    return value.endswith(".example") or (len(compact) >= 16 and len(set(compact)) == 1)


def _registry_host(image):
    first = image.split("/", 1)[0].split("@", 1)[0]
    if "." not in first and ":" not in first:
        return "registry-1.docker.io"
    return first.rsplit(":", 1)[0] if first.count(":") == 1 else first


def _tcp_probe(host, port, timeout=2.5):
    started = time.monotonic()
    with socket.create_connection((host, port), timeout=timeout):
        return round((time.monotonic() - started) * 1000)


def _oidc_probe(url, expected_issuer, timeout=3.5):
    started = time.monotonic()
    context = ssl.create_default_context()
    opener = build_opener(_NoRedirect(), HTTPSHandler(context=context))
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "AirportReadiness/1.0"})
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            raise ValueError(f"OIDC discovery returned HTTP {response.status}")
        body = response.read(65537)
    if len(body) > 65536:
        raise ValueError("OIDC discovery response is too large")
    document = json.loads(body)
    issuer = str(document.get("issuer", "")).rstrip("/")
    if issuer != expected_issuer.rstrip("/"):
        raise ValueError("OIDC discovery issuer does not match the configured issuer")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not str(document.get(key, "")).startswith("https://"):
            raise ValueError(f"OIDC discovery is missing secure {key}")
    return round((time.monotonic() - started) * 1000)


def _result(check_id, label, status, target, detail, remediation, latency_ms=None):
    return {"id": check_id, "label": label, "status": status, "target": target,
            "detail": detail, "remediation": remediation, "latencyMs": latency_ms}


def _tcp_check(check_id, label, host, port, allowed, probe):
    target = f"{host}:{port}"
    if _is_placeholder(host):
        return _result(check_id, label, "ACTION", target, "目前是示範用 placeholder，未發出網路請求。", "換成正式主機名稱，並由管理者加入 AIRPORT_CONNECTIVITY_ALLOWED_HOSTS。")
    if host.lower() not in allowed:
        return _result(check_id, label, "ACTION", target, "目標未在連線測試 allowlist；為防止 SSRF，本次未連線。", f"確認目標後將 {host} 加入 AIRPORT_CONNECTIVITY_ALLOWED_HOSTS。")
    try:
        latency = probe(host, port)
        return _result(check_id, label, "PASS", target, "TCP 端點可由 Demo 主機連線。", "下一步使用 Secret Manager 注入憑證，進行已驗證的服務測試。", latency)
    except (OSError, TimeoutError) as exc:
        return _result(check_id, label, "FAIL", target, f"TCP 連線失敗：{type(exc).__name__}", "檢查 DNS、路由、防火牆、TLS Proxy 與服務監聽狀態。")


def run_connectivity_checks(payload, http_probe=None, tcp_probe=None, allowed_hosts=None):
    config = validate_config(payload)
    http_probe = http_probe or _oidc_probe
    tcp_probe = tcp_probe or _tcp_probe
    allowed = {host.lower() for host in (allowed_hosts if allowed_hosts is not None else _allowed_hosts())}
    checks = []

    if config["provider"] == "entra":
        issuer = f"https://login.microsoftonline.com/{config['tenantId']}/v2.0"
        oidc_host = "login.microsoftonline.com"
        discovery = f"{issuer}/.well-known/openid-configuration"
        automatically_allowed = True
        placeholder = _is_placeholder(config["tenantId"])
    else:
        issuer = f"https://{config['oktaDomain']}/oauth2/default"
        oidc_host = config["oktaDomain"]
        discovery = f"{issuer}/.well-known/openid-configuration"
        automatically_allowed = oidc_host.endswith(".okta.com")
        placeholder = _is_placeholder(oidc_host)
    if placeholder:
        checks.append(_result("oidc", "OIDC Discovery", "ACTION", discovery, "身分識別資訊仍是示範值，未發出網路請求。", "填入正式 Tenant ID 或 Okta Domain 後重新測試。"))
    elif not automatically_allowed and oidc_host.lower() not in allowed:
        checks.append(_result("oidc", "OIDC Discovery", "ACTION", discovery, "自訂 OIDC Domain 未在 allowlist，本次未連線。", f"確認 Domain 後將 {oidc_host} 加入 AIRPORT_CONNECTIVITY_ALLOWED_HOSTS。"))
    else:
        try:
            latency = http_probe(discovery, issuer)
            checks.append(_result("oidc", "OIDC Discovery", "PASS", discovery, "Issuer、Authorization、Token 與 JWKS metadata 驗證通過。", "接著在 OIDC Gateway 設定 Redirect URI 與群組 Claim。", latency))
        except (HTTPError, URLError, OSError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            checks.append(_result("oidc", "OIDC Discovery", "FAIL", discovery, f"Discovery 驗證失敗：{type(exc).__name__}", "檢查 Tenant、Issuer、企業 Proxy、DNS 與 TLS 憑證鏈。"))

    checks.append(_tcp_check("nucleus", "Nucleus Service", config["nucleusHost"], 3009, allowed, tcp_probe))
    registry = _registry_host(config["kitImage"])
    checks.append(_tcp_check("registry", "Container Registry", registry, 443, allowed | {"registry-1.docker.io"}, tcp_probe))
    if config["siem"] == "none":
        checks.append(_result("siem", "SIEM Connector", "SKIPPED", "not configured", "設定中未選擇 SIEM。", "正式部署前選擇 Sentinel 或 Splunk。"))
    elif config["siem"] == "sentinel":
        status = "ACTION" if _is_placeholder(config["siemIdentifier"]) else "PASS"
        detail = "Workspace ID 仍是示範值；未使用 Shared Key。" if status == "ACTION" else "Workspace ID 格式有效；為避免接觸憑證，本階段不送出事件。"
        checks.append(_result("siem", "Microsoft Sentinel", status, config["siemIdentifier"], detail, "由 Secret Manager 提供 Shared Key，並透過 C3.8 SIEM 同步測試驗證。"))
    else:
        checks.append(_tcp_check("siem", "Splunk HEC", config["siemIdentifier"], 8088, allowed, tcp_probe))

    required = [check for check in checks if check["status"] != "SKIPPED"]
    passed = sum(check["status"] == "PASS" for check in required)
    overall = "FAIL" if any(check["status"] == "FAIL" for check in required) else "ACTION" if any(check["status"] == "ACTION" for check in required) else "PASS"
    return {"ok": overall == "PASS", "overall": overall, "score": round(passed / len(required) * 100) if required else 0,
            "passed": passed, "total": len(required), "checks": checks,
            "notice": "不保存輸入或憑證；未列入 allowlist 的私人服務不會由 Web Server 主動連線。"}
