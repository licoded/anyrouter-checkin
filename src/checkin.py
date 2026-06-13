#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AnyRouter 自动签到脚本

支持多账号签到，自动处理 acw_sc__v2 动态 Cookie。

用法：
  python3 src/checkin.py                                    # 使用默认配置
  python3 src/checkin.py --config config/config.json        # 指定配置文件
  python3 src/checkin.py --dry-run                          # 试运行（不实际签到）

配置文件：config/config.json
  从浏览器 F12 → Application → Cookies 获取 session 值

定时任务：
  crontab -e
  0 0 * * * /usr/bin/python3 /path/to/src/checkin.py >> /path/to/checkin.log 2>&1
  (UTC 0:00 = 北京时间 08:00)
"""

from __future__ import annotations

import sys
import os
import json
import time
import gzip
import argparse
import logging
import urllib.request
import urllib.error
from datetime import datetime

# 添加项目根目录到 sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.cookie_engine import CookieEngine

logger = logging.getLogger("checkin")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# NewAPI 默认 500000 quota = $1（运行时从 /api/status 动态读取真实值）
QUOTA_PER_UNIT = 500000


def log_blank(n: int = 1):
    """写真正的空行（无时间戳），仅到日志文件，不在终端显示。"""
    root = logging.getLogger()
    if not root.handlers:
        return
    for h in root.handlers:
        if isinstance(h, logging.FileHandler):
            try:
                h.stream.write("\n" * n)
                h.stream.flush()
            except Exception:
                pass


def _file_log(msg: str, level: int = logging.INFO):
    """写一行带时间戳的日志，仅到日志文件，不在终端显示。"""
    root = logging.getLogger()
    if not root.handlers:
        return
    record = logging.LogRecord("checkin", level, "", 0, msg, None, None)
    for h in root.handlers:
        if isinstance(h, logging.FileHandler):
            try:
                h.emit(record)
            except Exception:
                pass


def fetch_quota_per_unit(upstream: str, cookie_engine: CookieEngine,
                         http_proxy: str = "") -> int:
    """从站点 /api/status 读取真实的 quota_per_unit，失败则用默认值。"""
    try:
        acw = cookie_engine.get_cookie()
        status, data = make_request(
            f"{upstream}/api/status",
            method="GET",
            http_proxy=http_proxy,
            cookie=acw,
        )
        if status == 200:
            d = data.get("data", {})
            val = d.get("quota_per_unit")
            if val:
                logger.debug("从 /api/status 读取 quota_per_unit=%s", val)
                return int(val)
    except Exception as e:
        logger.debug("读取 quota_per_unit 失败，用默认值: %s", e)
    return QUOTA_PER_UNIT


def quota_to_usd(quota, per_unit: int = QUOTA_PER_UNIT) -> str:
    """将 NewAPI quota 换算为美元显示。"""
    try:
        q = float(quota)
        return f"${q / per_unit:.2f}"
    except (ValueError, TypeError):
        return str(quota)


def find_config(explicit: str = "") -> str:
    """按优先级查找配置文件：--config > $ANSROUTER_CONFIG > 当前目录 > ~/.config/anyrouter/"""
    candidates = []
    if explicit:
        candidates.append(explicit)
    env_path = os.environ.get("ANSROUTER_CONFIG", "")
    if env_path:
        candidates.append(env_path)
    candidates.append("config/config.json")  # 当前目录
    candidates.append(os.path.expanduser("~/.config/anyrouter/config.json"))
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return explicit or "config/config.json"  # 返回默认值，load 时报错


def load_config(config_path: str) -> dict:
    """加载配置文件（若不存在则自动查找）。"""
    if not os.path.exists(config_path):
        # 自动查找
        found = find_config(config_path)
        if found != config_path and os.path.exists(found):
            logger.debug("配置文件自动定位到: %s", found)
            config_path = found
        else:
            logger.error("配置文件不存在: %s", config_path)
            logger.info("查找位置: --config / $ANSROUTER_CONFIG / ./config/config.json / ~/.config/anyrouter/config.json")
            logger.info("请复制 config/config.example.json 并填写你的账号信息")
            sys.exit(1)

    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_request(url: str, method: str = "GET",
                 cookie: str = "", extra_headers: dict = None,
                 body: bytes = None, timeout: int = 30,
                 http_proxy: str = "") -> tuple:
    """
    发起 HTTP 请求，返回 (status_code, response_body_dict)。

    自动处理 gzip 解压。
    """
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json, text/html, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }
    if cookie:
        headers["Cookie"] = cookie
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    if http_proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": http_proxy, "https": http_proxy}))
    else:
        opener = urllib.request.build_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            if raw[:2] == b"\x1f\x8b":
                text = gzip.decompress(raw).decode("utf-8", errors="replace")
            else:
                text = raw.decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, {"raw": text}
    except urllib.error.HTTPError as e:
        raw = e.read()
        if raw[:2] == b"\x1f\x8b":
            text = gzip.decompress(raw).decode("utf-8", errors="replace")
        else:
            text = raw.decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"raw": text, "error": str(e)}
    except Exception as e:
        return 0, {"error": str(e)}


def check_in(account: dict, upstream: str, cookie_engine: CookieEngine,
              http_proxy: str = "") -> dict:
    """
    执行单个账号的签到。

    Args:
        account: {"name": "账号1", "session_cookie": "xxx", "user_id": "184391"}
        upstream: 上游 URL
        cookie_engine: cookie 引擎实例

    Returns:
        {"success": bool, "message": str, "account": str}
    """
    name = account.get("name", "未命名")
    session = account.get("session_cookie", "")
    user_id = account.get("user_id", "")
    sign_in_url = f"{upstream}/api/user/sign_in"

    if not session:
        return {"success": False, "message": "session_cookie 未配置", "account": name}

    # 获取 acw_sc__v2 动态 cookie
    acw_cookie = cookie_engine.get_cookie()
    full_cookie = f"session={session}"
    if acw_cookie:
        full_cookie = f"{acw_cookie}; {full_cookie}"

    logger.info("[%s] 正在签到 ...", name)

    # 发起签到请求 (POST)
    headers = {
        "Content-Type": "application/json",
        "Origin": upstream,
        "Referer": f"{upstream}/",
    }
    if user_id:
        headers["New-Api-User"] = str(user_id)

    status, data = make_request(
        sign_in_url,
        method="POST",
        http_proxy=http_proxy,
        cookie=full_cookie,
        extra_headers=headers,
        body=b"",
    )

    # 解析结果
    if status == 200:
        message = data.get("message", data.get("msg", ""))
        if not message:
            # 该站点签到机制：登录即签到，message 为空属正常
            message = "签到成功（今日已签到）"
        logger.info("[%s] ✅ %s", name, message)
        return {"success": True, "message": message, "account": name}
    elif status == 0:
        logger.error("[%s] ✖ 网络错误: %s", name, data.get("error", "未知"))
        return {"success": False, "message": f"网络错误: {data.get('error', '未知')}", "account": name}
    else:
        # 可能是已签到、cookie 过期等
        message = data.get("message", data.get("msg", str(data)))
        logger.warning("[%s] ✖ HTTP %d: %s", name, status, message)
        return {"success": False, "message": f"HTTP {status}: {message}", "account": name}


def query_balance(account: dict, upstream: str, cookie_engine: CookieEngine,
                  per_unit: int = QUOTA_PER_UNIT, http_proxy: str = "") -> dict:
    """
    查询单个账号的余额信息。

    Args:
        account: {"name": "账号1", "session_cookie": "xxx", "user_id": "184391"}
        upstream: 上游 URL
        cookie_engine: cookie 引擎实例
        per_unit: quota 换算率（默认 500000，即 50万=$1）

    Returns:
        {"account": str, "balance": str, "info": dict}
    """
    name = account.get("name", "未命名")
    session = account.get("session_cookie", "")
    user_id = account.get("user_id", "")
    self_url = f"{upstream}/api/user/self"

    if not session:
        return {"account": name, "balance": "未配置", "info": {}}

    # 获取 acw_sc__v2 动态 cookie
    acw_cookie = cookie_engine.get_cookie()
    full_cookie = f"session={session}"
    if acw_cookie:
        full_cookie = f"{acw_cookie}; {full_cookie}"

    # /api/user/self 需要 New-Api-User header
    headers = {}
    if user_id:
        headers["New-Api-User"] = str(user_id)

    status, data = make_request(
        self_url,
        method="GET",
        http_proxy=http_proxy,
        cookie=full_cookie,
        extra_headers=headers,
    )

    if status == 200:
        user_data = data.get("data", data)
        balance = user_data.get("quota", user_data.get("balance", "未知"))
        used = user_data.get("used_quota", user_data.get("used", "未知"))
        bal_usd = quota_to_usd(balance, per_unit)
        used_usd = quota_to_usd(used, per_unit)
        logger.info("[%s] 💰 余额: %s | 已用: %s", name, bal_usd, used_usd)
        return {"account": name, "balance": bal_usd, "used": used_usd, "info": user_data}
    else:
        logger.warning("[%s] 查询余额失败: HTTP %d", name, status)
        return {"account": name, "balance": f"查询失败 (HTTP {status})", "info": {}}


def main():
    parser = argparse.ArgumentParser(description="AnyRouter 自动签到")
    parser.add_argument("--config", "-c", default="config/config.json",
                        help="配置文件路径 (默认 config/config.json)")
    parser.add_argument("--dry-run", action="store_true",
                        help="试运行模式（不实际签到）")
    parser.add_argument("--query-balance", "-q", action="store_true",
                        help="只查询余额，不签到")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="详细日志")
    args = parser.parse_args()

    # 日志同时输出到终端和 checkin.log 文件（手动/自动签到都有记录）
    log_level = logging.DEBUG if args.verbose else logging.INFO
    log_format = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    # 日志写到固定用户目录（不随运行位置变），可通过 $ANSROUTER_LOG_DIR 覆盖
    _prodname = chr(97)+chr(110)+chr(121)+"router"
    _log_dir = os.environ.get("ANSROUTER_LOG_DIR") or os.path.join(os.path.expanduser("~"), ".local", "share", _prodname)
    os.makedirs(_log_dir, exist_ok=True)
    log_file = os.path.join(_log_dir, "checkin.log")
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    # 终端输出
    sh = logging.StreamHandler()
    sh.setFormatter(log_format)
    root_logger.addHandler(sh)
    # 文件输出（追加模式）
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(log_format)
    root_logger.addHandler(fh)
    # 运行分隔符：仅写入日志文件，不在终端显示
    log_blank(3)  # 开头三个空行
    _file_log("=" * 60)
    _file_log(">>> 新一次运行 <<<")
    _file_log("=" * 60)
    _file_log("日志文件: %s" % log_file)

    # 加载配置
    config = load_config(args.config)
    accounts = config.get("accounts", [])
    proxy_conf = config.get("proxy", {})
    upstream = proxy_conf.get("upstream", "https://anyrouter.top").rstrip("/")
    http_proxy = proxy_conf.get("http_proxy", "")

    if not accounts:
        logger.error("配置文件中没有账号信息，请检查 config/config.json")
        sys.exit(1)

    # 初始化 cookie 引擎
    cookie_engine = CookieEngine(
        upstream=upstream,
        cache_ttl_seconds=proxy_conf.get("cache_ttl_minutes", 30) * 60,
        http_proxy=http_proxy,
    )

    # 动态读取换算率（仅查询余额时需要）
    per_unit = QUOTA_PER_UNIT
    if args.query_balance:
        per_unit = fetch_quota_per_unit(upstream, cookie_engine, http_proxy)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 60)
    logger.info("AnyRouter %s - %s", "余额查询" if args.query_balance else "自动签到", now)
    logger.info("共 %d 个账号，上游: %s", len(accounts), upstream)
    logger.info("HTTP 代理: %s", http_proxy if http_proxy else "直连")
    if args.query_balance:
        logger.info("换算率: %d quota = $1", per_unit)
    logger.info("=" * 60)

    if args.dry_run:
        logger.info("⚠️ 试运行模式，不会实际操作")

    success_count = 0
    fail_count = 0
    results = []

    for i, account in enumerate(accounts, 1):
        log_blank()
        logger.info("-----> [%d/%d] %s", i, len(accounts), account.get("name", f"账号{i}"))

        if args.query_balance:
            if not args.dry_run:
                result = query_balance(account, upstream, cookie_engine, per_unit, http_proxy)
                results.append(result)
            continue

        if args.dry_run:
            logger.info("[试运行] 跳过签到")
            results.append({"success": True, "message": "试运行", "account": account.get("name", "")})
            success_count += 1
            continue

        result = check_in(account, upstream, cookie_engine, http_proxy)
        results.append(result)
        if result["success"]:
            success_count += 1
        else:
            fail_count += 1

        # 多账号间隔 2 秒，避免请求过快
        if i < len(accounts):
            time.sleep(2)

    # 汇总
    log_blank()
    logger.info("=" * 60)
    if args.query_balance:
        logger.info("余额查询完成:")
        for r in results:
            logger.info("  %s: 💰 %s", r.get("account", "?"), r.get("balance", "未知"))
    else:
        logger.info("签到完成: 成功 %d, 失败 %d", success_count, fail_count)
        for r in results:
            status = "✔" if r["success"] else "✖"
            logger.info("  %s %s: %s", status, r["account"], r["message"])
    logger.info("=" * 60)

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
