"""Configure an Nginx Proxy Manager host and SSL certificate via NPM's local API."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request
from typing import Any


def npm_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    token: str = "",
    payload: dict[str, Any] | None = None,
    timeout: float = 60.0,
) -> Any:
    """Send an HTTP JSON request to the Nginx Proxy Manager REST API."""
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"NPM API {method} {path} 失败 (HTTP {exc.code}): {body}") from exc


def find_matching_cert_id(certs: list[dict[str, Any]], domain: str) -> int | None:
    """Return an existing certificate ID matching domain or its wildcard parent."""
    parts = domain.split(".", 1)
    wildcard = f"*.{parts[1]}" if len(parts) == 2 else ""
    for cert in certs:
        names = [str(n).lower() for n in (cert.get("domain_names") or [])]
        if domain.lower() in names or (wildcard and wildcard.lower() in names):
            return int(cert["id"])
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="自动在本地 NPM 中添加反代与 HTTPS 证书")
    parser.add_argument("--npm-url", default="http://127.0.0.1:81", help="NPM API 地址")
    parser.add_argument("--email", default="admin@example.com", help="NPM 管理员邮箱")
    parser.add_argument("--password", default="", help="NPM 管理员密码（留空则交互输入）")
    parser.add_argument("--domain", default="bili.example.com", help="要绑定的域名")
    parser.add_argument("--forward-host", default="172.20.0.1", help="反代目标 IP")
    parser.add_argument("--forward-port", type=int, default=8765, help="反代目标端口")
    args = parser.parse_args()

    password = args.password or getpass.getpass(f"请输入 NPM 管理员 ({args.email}) 密码: ")
    if not password:
        print("未输入密码，已取消。", file=sys.stderr)
        return 1

    print("1/4 登录 NPM...")
    auth_res = npm_request(
        args.npm_url,
        "/api/tokens",
        method="POST",
        payload={"identity": args.email, "secret": password},
    )
    token = auth_res.get("token", "")
    if not token:
        print("登录失败：未获取到 token", file=sys.stderr)
        return 1

    print("2/4 检查是否已存在同名代理...")
    hosts = npm_request(args.npm_url, "/api/nginx/proxy-hosts", token=token)
    for host in hosts:
        if args.domain.lower() in [str(d).lower() for d in (host.get("domain_names") or [])]:
            print(f"NPM 中已存在 {args.domain} 的 Proxy Host (ID: {host.get('id')})，无需重复创建。")
            return 0

    print("3/4 检查或申请 HTTPS 证书...")
    certs = npm_request(args.npm_url, "/api/nginx/certificates", token=token)
    cert_id = find_matching_cert_id(certs, args.domain)
    if cert_id is not None:
        print(f"已找到可复用的 SSL 证书 (ID: {cert_id})。")
    else:
        print(f"正在为 {args.domain} 申请 Let's Encrypt 免费证书（请确保 DNS 已指向本机）...")
        cert_res = npm_request(
            args.npm_url,
            "/api/nginx/certificates",
            method="POST",
            token=token,
            payload={
                "domain_names": [args.domain],
                "meta": {
                    "dns_challenge": False,
                },
                "provider": "letsencrypt",
            },
            timeout=120.0,
        )
        cert_id = int(cert_res["id"])
        print(f"SSL 证书申请成功 (ID: {cert_id})。")

    print("4/4 创建 Proxy Host...")
    host_res = npm_request(
        args.npm_url,
        "/api/nginx/proxy-hosts",
        method="POST",
        token=token,
        payload={
            "domain_names": [args.domain],
            "forward_scheme": "http",
            "forward_host": args.forward_host,
            "forward_port": args.forward_port,
            "access_list_id": 0,
            "certificate_id": cert_id,
            "ssl_forced": True,
            "caching_enabled": False,
            "block_exploits": True,
            "advanced_config": "",
            "meta": {},
            "allow_websocket_upgrade": True,
            "http2_support": True,
            "enabled": True,
            "locations": [],
        },
    )
    print(f"完成！已创建 Proxy Host (ID: {host_res.get('id')}) -> https://{args.domain}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
