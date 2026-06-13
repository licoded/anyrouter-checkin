#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
acw_sc_v2 动态 Cookie 计算引擎

原理：
  1. 请求目标 URL，阿里 WAF (Tengine) 返回 JS 挑战页面
  2. 从 HTML 中提取 <script> 标签内的 OB 混淆 JS 代码
  3. 构造 Node.js 沙箱（模拟 document.cookie / location.reload）
  4. 执行 JS 得到 acw_sc__v2 cookie 值
  5. 缓存 cookie（默认 30 分钟 TTL）
"""

from __future__ import annotations

import re
import time
import gzip
import subprocess
import shutil
import urllib.request
import urllib.error
import json
import logging

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Node.js 沙箱模板：模拟 document.cookie setter/getter + location.reload
_NODE_SANDBOX = r"""
const cookieMap = {};

const document = {
    set cookie(val) {
        const mainPart = val.split(';')[0];
        const eqIndex = mainPart.indexOf('=');
        if (eqIndex > 0) {
            const key = mainPart.slice(0, eqIndex).trim();
            const value = mainPart.slice(eqIndex + 1).trim();
            cookieMap[key] = value;
        }
    },
    get cookie() {
        return Object.entries(cookieMap).map(([k, v]) => k + '=' + v).join('; ');
    },
    location: { reload() {} }
};
const location = document.location;

try {
    (function(){
        __SCRIPT__
    })();
} catch(e) {}

// 输出结果到 stdout（取最后一行 JSON）
process.stdout.write(JSON.stringify(cookieMap));
"""


class CookieEngine:
    """acw_sc_v2 动态 Cookie 计算引擎，带缓存。"""

    def __init__(self, upstream: str = "https://anyrouter.top",
                 cache_ttl_seconds: int = 1800,
                 http_proxy: str = ""):
        """
        Args://anyrouter.top
            cache_ttl_seconds: cookie 缓存时间（秒），默认 30 分钟
            http_proxy: HTTP 代理地址（如 http://127.0.0.1:7897），为空则直连
        """
        self.upstream = upstream.rstrip("/")
        self.cache_ttl = cache_ttl_seconds
        self.http_proxy = http_proxy
        self._cached_cookie = None
        self._cache_expire_at = 0.0
        self._node_bin = shutil.which("node")
        # 构造带代理的 opener
        if http_proxy:
            proxy_handler = urllib.request.ProxyHandler({"http": http_proxy, "https": http_proxy})
            self._opener = urllib.request.build_opener(proxy_handler)
        else:
            self._opener = urllib.request.build_opener()

    def get_cookie(self, force_refresh: bool = False) -> str | None:
        """
        获取 acw_sc__v2 cookie，优先使用缓存。

        Args:
            force_refresh: 是否强制刷新（忽略缓存）

        Returns:
            cookie 字符串，如 "acw_sc__v2=xxxxx"，失败返回 None
        """
        if not force_refresh and self._cached_cookie and time.time() < self._cache_expire_at:
            remaining = int(self._cache_expire_at - time.time())
            logger.debug("使用缓存 cookie，剩余 %ds", remaining)
            return self._cached_cookie

        logger.info("正在获取新的 acw_sc__v2 cookie ...")
        cookie = self._fetch_and_compute_cookie()
        if cookie:
            self._cached_cookie = cookie
            self._cache_expire_at = time.time() + self.cache_ttl
            logger.info("cookie 获取成功: %s", cookie[:40] + "...")
        else:
            logger.error("cookie 获取失败")
        return cookie

    def clear_cache(self):
        """清除缓存。"""
        self._cached_cookie = None
        self._cache_expire_at = 0.0
        logger.info("Cookie 缓存已清除")

    def cache_status(self) -> dict:
        """返回缓存状态信息。"""
        remaining = max(0, self._cache_expire_at - time.time())
        return {
            "cached": self._cached_cookie is not None,
            "cookie": self._cached_cookie,
            "expire_at": self._cache_expire_at,
            "ttl_remaining": int(remaining),
            "ttl_remaining_human": f"{int(remaining // 60)}m {int(remaining % 60)}s",
        }

    # ── 内部方法 ──

    def _fetch_and_compute_cookie(self) -> str | None:
        """请求上游页面 → 提取 JS 挑战 → Node.js 执行 → 返回 cookie。"""
        # 1. 检查 Node.js
        if not self._node_bin:
            logger.error("未找到 Node.js，无法执行 JS 挑战代码。请安装: https://nodejs.org")
            return None

        # 2. 请求上游，获取挑战页面 HTML
        html = self._fetch_challenge_page()
        if not html:
            return None

        # 3. 提取 <script> 标签
        scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)
        if not scripts:
            logger.debug("页面中未找到 <script> 标签（可能不需要挑战）")
            return None

        logger.debug("找到 %d 个 <script> 标签，尝试执行 ...", len(scripts))

        # 4. 逐个执行，返回第一个成功的 cookie
        for i, script_content in enumerate(scripts):
            cookie = self._run_node_sandbox(script_content)
            if cookie:
                logger.debug("第 %d 个 script 标签计算成功", i + 1)
                return cookie

        logger.debug("所有 script 标签均未产出 cookie")
        return None

    def _fetch_challenge_page(self) -> str | None:
        """请求上游 URL，返回解压后的 HTML。"""
        try:
            req = urllib.request.Request(
                self.upstream,
                headers={
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Accept-Encoding": "gzip, deflate",
                },
            )
            with self._opener.open(req, timeout=15) as resp:
                raw = resp.read()
                if raw[:2] == b"\x1f\x8b":
                    return gzip.decompress(raw).decode("utf-8", errors="replace")
                return raw.decode("utf-8", errors="replace")
        except urllib.error.URLError as e:
            logger.error("请求上游失败: %s", e)
            return None
        except Exception as e:
            logger.error("获取挑战页面异常: %s", e)
            return None

    def _run_node_sandbox(self, js_code: str) -> str | None:
        """
        在 Node.js 沙箱中执行 JS 挑战代码，捕获 document.cookie 设置。

        Returns:
            cookie 字符串，如 "acw_sc__v2=xxxxx"
        """
        node_script = _NODE_SANDBOX.replace("__SCRIPT__", js_code)

        try:
            result = subprocess.run(
                [self._node_bin, "-e", node_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                logger.debug("Node.js 执行失败 (rc=%d): %s", result.returncode, result.stderr[:200])
                return None

            stdout = result.stdout.strip()
            if not stdout:
                return None

            # Node.js stdout 可能有多行（比如 console.error 输出），
            # 取最后一行作为 JSON 结果
            lines = stdout.split("\n")
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    cookie_data = json.loads(line)
                    if cookie_data and isinstance(cookie_data, dict):
                        return "; ".join(f"{k}={v}" for k, v in cookie_data.items())
                except json.JSONDecodeError:
                    continue

            logger.debug("Node.js stdout 中无有效 JSON: %s", stdout[:200])
            return None

        except subprocess.TimeoutExpired:
            logger.debug("Node.js 执行超时")
            return None
        except Exception as e:
            logger.debug("Node.js 执行异常: %s", e)
            return None


def get_cookie_with_node(upstream: str = "https://anyrouter.top") -> str | None:
    """
    独立工具函数：一次性获取 acw_sc__v2 cookie（不使用缓存）。

    Returns:
        cookie 字符串，如 "acw_sc__v2=xxxxx"
    """
    engine = CookieEngine(upstream=upstream, cache_ttl_seconds=0)
    return engine.get_cookie(force_refresh=True)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    engine = CookieEngine()
    cookie = engine.get_cookie()
    if cookie:
        print(f"\n✅ Cookie: {cookie}")
        print(f"📊 Cache: {json.dumps(engine.cache_status(), indent=2, ensure_ascii=False)}")
    else:
        print("\n❌ 获取 cookie 失败")
