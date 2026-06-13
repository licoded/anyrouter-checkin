#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AnyRouter 反向代理服务

自动处理 acw_sc__v2 动态 Cookie，使 CC-Switch 等客户端能正常查询余额。

用法：
  python3 src/proxy.py                          # 默认 0.0.0.0:8000
  python3 src/proxy.py --port 9000              # 自定义端口
  python3 src/proxy.py --upstream https://xxx   # 自定义上游

CC-Switch 配置：
  请求地址 → http://localhost:8000（替代 https://anyrouter.top）
"""

from __future__ import annotations

import sys
import os
import json
import argparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, urljoin
import urllib.request
import urllib.error
import logging

# 添加项目根目录到 sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.cookie_engine import CookieEngine

logger = logging.getLogger("proxy")


class ProxyHandler(BaseHTTPRequestHandler):
    """HTTP 反向代理 Handler，自动注入 acw_sc__v2 cookie。"""

    # 类级别共享的 cookie 引擎（由 serve() 设置）
    cookie_engine: CookieEngine = None  # type: ignore
    upstream: str = "https://anyrouter.top"

    def do_GET(self):
        self._proxy_request()

    def do_POST(self):
        self._proxy_request()

    def do_PUT(self):
        self._proxy_request()

    def do_DELETE(self):
        self._proxy_request()

    def do_PATCH(self):
        self._proxy_request()

    def do_HEAD(self):
        self._proxy_request()

    def do_OPTIONS(self):
        self._proxy_request()

    def _proxy_request(self):
        """核心代理逻辑：获取 cookie → 构造请求 → 转发响应。"""
        parsed = urlparse(self.upstream)
        target_url = f"{parsed.scheme}://{parsed.netloc}{self.path}"

        # 特殊路径：管理端点
        if self.path == "/":
            self.send_response(302)
            self.send_header("Location", "https://linux.do")
            self.end_headers()
            return

        if self.path == "/proxy-status":
            self._send_json({
                "status": "running",
                "upstream": self.upstream,
                "cookie": self.cookie_engine.cache_status(),
            })
            return

        if self.path == "/proxy-cache-clear":
            self.cookie_engine.clear_cache()
            self._send_json({"success": True, "message": "Cache cleared"})
            return

        # 获取动态 cookie
        cookie = self.cookie_engine.get_cookie()

        # 读取请求体
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else None

        # 构造转发的 headers
        headers = {}
        for key, value in self.headers.items():
            # 跳过 hop-by-hop headers
            if key.lower() in ("host", "connection", "transfer-encoding",
                               "content-length", "accept-encoding"):
                continue
            headers[key] = value

        # 设置上游需要的 headers
        headers["Host"] = parsed.netloc
        headers["Origin"] = f"{parsed.scheme}://{parsed.netloc}"
        headers["Referer"] = f"{parsed.scheme}://{parsed.netloc}/"

        # 注入 acw_sc__v2 cookie
        existing_cookie = headers.get("Cookie", "")
        if cookie:
            headers["Cookie"] = f"{cookie}; {existing_cookie}".strip("; ")

        # 发起上游请求
        try:
            req = urllib.request.Request(
                target_url,
                data=body,
                headers=headers,
                method=self.command,
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_body = resp.read()
                self.send_response(resp.status)
                # 转发响应 headers（跳过 hop-by-hop）
                for key, value in resp.getheaders():
                    if key.lower() in ("transfer-encoding", "connection",
                                       "keep-alive", "content-encoding"):
                        continue
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(resp_body)

        except urllib.error.HTTPError as e:
            logger.warning("上游返回 %d: %s %s", e.code, self.command, self.path)
            self.send_response(e.code)
            resp_body = e.read()
            for key, value in e.headers.items():
                if key.lower() in ("transfer-encoding", "connection",
                                   "content-encoding"):
                    continue
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(resp_body)

        except Exception as e:
            logger.error("代理请求异常: %s", e)
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": str(e)}).encode())

    def _send_json(self, data: dict):
        """发送 JSON 响应。"""
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data, indent=2, ensure_ascii=False).encode())

    def log_message(self, format, *args):
        """自定义日志格式。"""
        logger.info("%s %s", self.address_string(), format % args)


def serve(host: str = "0.0.0.0", port: int = 8000,
          upstream: str = "https://anyrouter.top",
          cache_ttl: int = 1800,
          http_proxy: str = ""):
    """启动反向代理服务。"""
    # 设置共享状态
    ProxyHandler.cookie_engine = CookieEngine(
        upstream=upstream,
        cache_ttl_seconds=cache_ttl,
        http_proxy=http_proxy,
    )
    ProxyHandler.upstream = upstream

    server = HTTPServer((host, port), ProxyHandler)
    logger.info("🚀 反向代理启动: http://%s:%d → %s", host, port, upstream)
    logger.info("📊 管理端点: http://%s:%d/proxy-status", host, port)
    logger.info("🗑️ 清除缓存: http://%s:%d/proxy-cache-clear", host, port)
    logger.info("⏱️ Cookie 缓存 TTL: %d 分钟", cache_ttl // 60)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("收到中断信号，停止服务...")
        server.shutdown()


def main():
    parser = argparse.ArgumentParser(description="AnyRouter 反向代理服务")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址 (默认 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="监听端口 (默认 8000)")
    parser.add_argument("--upstream", default="https://anyrouter.top", help="上游 URL")
    parser.add_argument("--cache-ttl", type=int, default=1800, help="Cookie 缓存时间(秒, 默认 1800)")
    parser.add_argument("--proxy", default="", help="HTTP 代理地址 (如 http://127.0.0.1:7897)")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    serve(host=args.host, port=args.port, upstream=args.upstream, cache_ttl=args.cache_ttl, http_proxy=args.proxy)


if __name__ == "__main__":
    main()
