#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
acw_sc_v2 动态 Cookie 计算引擎

原理：
  1. 请求目标 URL，阿里 WAF 返回 JS 挑战页面
  2. 从 HTML 中提取 <script> 标签内的 JS 代码
  3. 模拟 document.cookie 和 document.location 对象
  4. 执行 eval() 计算 acw_sc_v2 cookie 值
  5. 缓存 cookie（默认 30 分钟 TTL）
"""

import re
import time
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


class CookieEngine:
    """acw_sc_v2 动态 Cookie 计算引擎，带缓存。"""

    def __init__(self, upstream: str = "https://anyrouter.top",
                 cache_ttl_seconds: int = 1800):
        """
        Args:
            upstream: 上游 URL，如 https://anyrouter.top
            cache_ttl_seconds: cookie 缓存时间（秒），默认 30 分钟
        """
        self.upstream = upstream.rstrip("/")
        self.cache_ttl = cache_ttl_seconds
        self._cached_cookie = None
        self._cache_expire_at = 0.0

    def get_cookie(self, force_refresh: bool = False) -> str | None:
        """
        获取 acw_sc_v2 cookie，优先使用缓存。

        Args:
            force_refresh: 是否强制刷新（忽略缓存）

        Returns:
            cookie 字符串，如 "acw_sc_v2=xxxxx"，失败返回 None
        """
        if not force_refresh and self._cached_cookie and time.time() < self._cache_expire_at:
            remaining = int(self._cache_expire_at - time.time())
            logger.debug("使用缓存 cookie，剩余 %ds", remaining)
            return self._cached_cookie

        logger.info("正在获取新的 acw_sc_v2 cookie ...")
        cookie = self._fetch_and_compute_cookie()
        if cookie:
            self._cached_cookie = cookie
            self._cache_expire_at = time.time() + self.cache_ttl
            logger.info("acw_sc_v2 cookie 获取成功: %s", cookie[:30] + "...")
        else:
            logger.error("acw_sc_v2 cookie 获取失败")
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

    def _fetch_and_compute_cookie(self) -> str | None:
        """请求上游页面，提取 JS 挑战，计算 cookie。"""
        try:
            req = urllib.request.Request(
                self.upstream,
                headers={
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")

            return self._extract_cookie_from_html(html)

        except urllib.error.URLError as e:
            logger.error("请求上游失败: %s", e)
            return None
        except Exception as e:
            logger.error("获取 cookie 异常: %s", e)
            return None

    def _extract_cookie_from_html(self, html: str) -> str | None:
        """从 HTML 中提取 <script> 标签并执行计算 cookie。"""
        scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)
        if not scripts:
            logger.debug("页面中未找到 <script> 标签（可能不需要挑战）")
            return None

        last_error = None
        for i, script_content in enumerate(scripts):
            cookie = self._execute_script_for_cookie(script_content)
            if cookie:
                logger.debug("第 %d 个 script 标签计算成功", i + 1)
                return cookie
            last_error = "script executed but no cookie set"

        logger.debug("所有 script 标签均未产出 cookie: %s", last_error)
        return None

    def _execute_script_for_cookie(self, script_content: str) -> str | None:
        """
        在沙箱环境中执行 JS 挑战代码，捕获 document.cookie 设置。

        使用 Python 的 exec 模拟 eval，通过 proxy document 对象捕获 cookie。
        """
        cookie_map = {}

        class DocumentProxy:
            """模拟浏览器的 document 对象。"""

            @property
            def cookie(self):
                return "; ".join(f"{k}={v}" for k, v in cookie_map.items())

            @cookie.setter
            def cookie(self, val: str):
                # 只取 key=value 部分，忽略 ; path= 等属性
                main_part = val.split(";")[0]
                eq_index = main_part.find("=")
                if eq_index > 0:
                    key = main_part[:eq_index].strip()
                    value = main_part[eq_index + 1:].strip()
                    cookie_map[key] = value
                    logger.debug("捕获 cookie: %s=%s...", key, value[:20])

        class LocationProxy:
            """模拟浏览器的 location 对象。"""
            def reload(self):
                pass  # 忽略 reload 调用

        document = DocumentProxy()
        location = LocationProxy()

        # 构造 JS 执行所需的 Python 环境
        # 注意：原版 JS 使用 eval()，这里我们用 Python 的 exec() 来模拟
        # acw_sc_v2 的算法是纯数学运算，不依赖浏览器环境
        sandbox_globals = {
            "document": document,
            "location": location,
            "window": type("Window", (), {"location": location})(),
        }

        try:
            # 将 JS 代码包装在 IIFE 中执行
            wrapped = f"(function(){{\n{script_content}\n}})();"

            # 使用 PyExecJS 或直接尝试通过简单转换执行
            # 由于 acw_sc_v2 是纯算法，我们尝试用 Python 的 exec
            # 先尝试转换为 Python 可执行的代码
            result = self._try_execute_js(script_content, sandbox_globals)
            if result and cookie_map:
                return "; ".join(f"{k}={v}" for k, v in cookie_map.items())

        except Exception as e:
            logger.debug("执行脚本失败: %s", e)

        if cookie_map:
            return "; ".join(f"{k}={v}" for k, v in cookie_map.items())
        return None

    def _try_execute_js(self, js_code: str, sandbox: dict) -> bool:
        """
        尝试执行 JS 代码。

        由于 acw_sc_v2 是 OB 混淆的 JS，纯 Python exec 无法直接执行。
        我们需要借助 Node.js 来执行，或者手动解混淆后转换为 Python。

        策略：优先使用 Node.js（如果可用），否则尝试 subprocess 调用。
        """
        import subprocess
        import shutil

        node_bin = shutil.which("node")
        if not node_bin:
            logger.warning("未找到 Node.js，无法执行 JS 挑战代码")
            return False

        # 构造 Node.js 脚本：模拟 document.cookie 和 location.reload
        node_script = """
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

// 输出 cookie
console.log(JSON.stringify(cookieMap));
""".replace("__SCRIPT__", js_code)

        try:
            result = subprocess.run(
                [node_bin, "-e", node_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                cookie_data = json.loads(result.stdout.strip())
                if cookie_data:
                    # 将结果写入 sandbox 的 cookie_map
                    sandbox["_node_cookies"] = cookie_data
                    return True
        except (subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            logger.debug("Node.js 执行超时或解析失败: %s", e)
        except Exception as e:
            logger.debug("Node.js 执行异常: %s", e)

        return False


def get_cookie_with_node(upstream: str = "https://anyrouter.top") -> str | None:
    """
    使用 Node.js 独立计算 acw_sc_v2 cookie（不依赖缓存）。

    Returns:
        cookie 字符串，如 "acw_sc_v2=xxxxx"
    """
    import subprocess
    import shutil

    node_bin = shutil.which("node")
    if not node_bin:
        logger.error("需要 Node.js 来执行 JS 挑战代码")
        return None

    # 先获取挑战页面
    try:
        req = urllib.request.Request(
            upstream,
            headers={"User-Agent": DEFAULT_USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        logger.error("请求上游失败: %s", e)
        return None

    # 提取 script 标签
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)
    if not scripts:
        logger.info("页面无 JS 挑战，可能不需要 acw_sc_v2")
        return None

    for script_content in scripts:
        node_script = """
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
} catch(e) { console.error(e.message); }

console.log(JSON.stringify(cookieMap));
""".replace("__SCRIPT__", script_content)

        try:
            result = subprocess.run(
                [node_bin, "-e", node_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                # 取最后一行（JSON 输出）
                lines = result.stdout.strip().split("\n")
                for line in reversed(lines):
                    try:
                        cookie_data = json.loads(line)
                        if cookie_data:
                            return "; ".join(f"{k}={v}" for k, v in cookie_data.items())
                    except json.JSONDecodeError:
                        continue
        except subprocess.TimeoutExpired:
            logger.debug("Node.js 执行超时")
        except Exception as e:
            logger.debug("Node.js 执行异常: %s", e)

    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    engine = CookieEngine()
    cookie = engine.get_cookie()
    if cookie:
        print(f"✅ Cookie: {cookie}")
        print(f"📊 Cache: {json.dumps(engine.cache_status(), indent=2, ensure_ascii=False)}")
    else:
        print("❌ 获取 cookie 失败")
