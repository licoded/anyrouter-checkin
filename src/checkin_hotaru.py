#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HotaruAPI 自动签到脚本（纯标准库，无 browser-harness / 无 acw / 无代理）

HotaruAPI 签到本质是无 body 的 POST {upstream}/api/user/checkin，认证只靠 session
cookie（实测 curl 直连 200）。所以这里用 urllib 直接打 HTTP，照搬 checkin.py 的
配置 + 日志 + 运行分隔符骨架，但去掉 cookie_engine / node / http_proxy。

用法：
  python3 src/checkin_hotaru.py                  # 签到
  python3 src/checkin_hotaru.py --query-balance  # 只查余额
  python3 src/checkin_hotaru.py --dry-run -v     # 试运行

配置查找：--config > $HOTARU_CONFIG > ./config/config_hotaru.json > ~/.config/hotaru/config.json
日志：~/.local/share/hotaru/checkin.log（$HOTARU_LOG_DIR 可覆盖）
"""

from __future__ import annotations

import sys
import os
import json
import gzip
import argparse
import logging
import urllib.request
import urllib.error
from datetime import datetime

logger = logging.getLogger("checkin_hotaru")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# NewAPI 默认 500000 quota = $1（-q 时从 /api/status 动态读取真实值）
QUOTA_PER_UNIT = 500000

DEFAULT_UPSTREAM = "https://hotaruapi.com"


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
    record = logging.LogRecord("checkin_hotaru", level, "", 0, msg, None, None)
    for h in root.handlers:
        if isinstance(h, logging.FileHandler):
            try:
                h.emit(record)
            except Exception:
                pass


def find_config(explicit: str = "") -> str:
    """按优先级查找配置文件：--config > $HOTARU_CONFIG > 当前目录 > ~/.config/hotaru/"""
    candidates = []
    if explicit:
        candidates.append(explicit)
    env_path = os.environ.get("HOTARU_CONFIG", "")
    if env_path:
        candidates.append(env_path)
    candidates.append("config/config_hotaru.json")  # 当前目录
    candidates.append(os.path.expanduser("~/.config/hotaru/config.json"))
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return explicit or "config/config_hotaru.json"


def load_config(config_path: str) -> dict:
    if not os.path.exists(config_path):
        found = find_config(config_path)
        if found != config_path and os.path.exists(found):
            logger.debug("配置文件自动定位到: %s", found)
            config_path = found
        else:
            logger.error("配置文件不存在: %s", config_path)
            logger.info("查找位置: --config / $HOTARU_CONFIG / ./config/config_hotaru.json / ~/.config/hotaru/config.json")
            logger.info("请复制 config/config_hotaru.example.json 并填写你的账号信息")
            sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_request(url: str, method: str = "GET",
                 cookie: str = "", extra_headers: dict = None,
                 body: bytes = None, timeout: int = 30) -> tuple:
    """
    发起 HTTP 请求，返回 (status_code, response_body_dict)。自动处理 gzip 解压。
    HotaruAPI 直连即可，无代理。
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
    opener = urllib.request.build_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            text = gzip.decompress(raw).decode("utf-8", "replace") if raw[:2] == b"\x1f\x8b" else raw.decode("utf-8", "replace")
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, {"raw": text}
    except urllib.error.HTTPError as e:
        raw = e.read()
        text = gzip.decompress(raw).decode("utf-8", "replace") if raw[:2] == b"\x1f\x8b" else raw.decode("utf-8", "replace")
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"raw": text, "error": str(e)}
    except Exception as e:
        return 0, {"error": str(e)}


def quota_to_usd(quota, per_unit: int = QUOTA_PER_UNIT) -> str:
    try:
        return f"${float(quota) / per_unit:.2f}"
    except (ValueError, TypeError):
        return str(quota)


def fetch_quota_per_unit(upstream: str) -> int:
    """从 /api/status 读取真实 quota_per_unit（公开接口，无需认证），失败回退默认值。"""
    try:
        status, data = make_request(f"{upstream}/api/status", method="GET")
        if status == 200:
            val = data.get("data", {}).get("quota_per_unit")
            if val:
                logger.debug("从 /api/status 读取 quota_per_unit=%s", val)
                return int(val)
    except Exception as e:
        logger.debug("读取 quota_per_unit 失败，用默认值: %s", e)
    return QUOTA_PER_UNIT


def check_in(account: dict, upstream: str) -> dict:
    """
    执行单个账号签到。POST {upstream}/api/user/checkin，无 body。

    响应判定（HTTP 恒 200，看 body.success）：
      success:true            -> 真签到成功
      success:false + 已签到   -> 今日已签（算成功）
      其它 success:false / 非200 / 网络错 -> 真失败（exit 1）

    Returns: {"success","already","message","account"}
    """
    name = account.get("name", "未命名")
    session = account.get("session_cookie", "")
    user_id = account.get("user_id", "")
    url = f"{upstream}/api/user/checkin"

    if not session:
        return {"success": False, "already": False, "message": "session_cookie 未配置", "account": name}

    headers = {
        "Content-Type": "application/json",
        "Origin": upstream,
        "Referer": f"{upstream}/console/personal",
    }
    if user_id:
        headers["New-Api-User"] = str(user_id)

    logger.info("[%s] 正在签到 ...", name)
    status, data = make_request(
        url, method="POST", cookie=f"session={session}",
        extra_headers=headers, body=b"",
    )

    if status == 0:
        msg = data.get("error", "未知")
        logger.error("[%s] ✖ 网络错误: %s", name, msg)
        return {"success": False, "already": False, "message": f"网络错误: {msg}", "account": name}

    if status != 200:
        # 多半是 cookie 过期（401/403）或被限流
        msg = data.get("message", data.get("msg", str(data)))
        logger.warning("[%s] ✖ HTTP %d: %s", name, status, msg)
        return {"success": False, "already": False, "message": f"HTTP {status}: {msg}", "account": name}

    # status == 200
    success = bool(data.get("success", False))
    message = data.get("message", data.get("msg", ""))

    if success:
        quota = (data.get("data") or {}).get("quota_awarded")
        if quota is not None:
            msg = f"签到成功 +{quota} quota ({quota_to_usd(quota)})"
        else:
            msg = message or "签到成功"
        logger.info("[%s] ✅ %s", name, msg)
        return {"success": True, "already": False, "message": msg, "account": name}

    # success:false —— 看 message 区分「今日已签到」vs 真失败
    low = (message or "").lower()
    if "已签到" in (message or "") or "already" in low:
        logger.info("[%s] ✔ 今日已签到（无需重复）", name)
        return {"success": True, "already": True, "message": "今日已签到", "account": name}

    logger.warning("[%s] ✖ 签到失败: %s", name, message or str(data))
    return {"success": False, "already": False, "message": message or str(data), "account": name}


def query_balance(account: dict, upstream: str, per_unit: int = QUOTA_PER_UNIT) -> dict:
    """GET {upstream}/api/user/self 查询余额（quota / used_quota -> USD）。"""
    name = account.get("name", "未命名")
    session = account.get("session_cookie", "")
    user_id = account.get("user_id", "")
    url = f"{upstream}/api/user/self"

    if not session:
        return {"account": name, "balance": "未配置", "info": {}}

    headers = {}
    if user_id:
        headers["New-Api-User"] = str(user_id)

    status, data = make_request(url, method="GET", cookie=f"session={session}", extra_headers=headers)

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
    parser = argparse.ArgumentParser(description="HotaruAPI 自动签到")
    parser.add_argument("--config", "-c", default="config/config_hotaru.json",
                        help="配置文件路径 (默认 config/config_hotaru.json)")
    parser.add_argument("--dry-run", action="store_true", help="试运行模式（不实际签到）")
    parser.add_argument("--query-balance", "-q", action="store_true", help="只查询余额，不签到")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    args = parser.parse_args()

    # 日志：终端 + 文件双输出
    log_level = logging.DEBUG if args.verbose else logging.INFO
    log_format = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    # 日志目录明文 hotaru（不抄 checkin.py 的 chr() 混淆——对 hotaru 无意义且便于调试）
    _log_dir = os.environ.get("HOTARU_LOG_DIR") or os.path.join(os.path.expanduser("~"), ".local", "share", "hotaru")
    os.makedirs(_log_dir, exist_ok=True)
    log_file = os.path.join(_log_dir, "checkin.log")
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    sh = logging.StreamHandler()
    sh.setFormatter(log_format)
    root_logger.addHandler(sh)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(log_format)
    root_logger.addHandler(fh)
    log_blank(3)
    _file_log("=" * 60)
    _file_log(">>> 新一次运行 <<<")
    _file_log("=" * 60)
    _file_log("日志文件: %s" % log_file)

    config = load_config(args.config)
    accounts = config.get("accounts", [])
    upstream = config.get("upstream", DEFAULT_UPSTREAM).rstrip("/")

    if not accounts:
        logger.error("配置文件中没有账号信息，请检查 config_hotaru.json")
        sys.exit(1)

    # 动态换算率（仅查询余额时需要，签到用默认值即可，与 checkin.py 一致）
    per_unit = QUOTA_PER_UNIT
    if args.query_balance:
        per_unit = fetch_quota_per_unit(upstream)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 60)
    logger.info("HotaruAPI %s - %s", "余额查询" if args.query_balance else "自动签到", now)
    logger.info("共 %d 个账号，上游: %s（直连，无代理）", len(accounts), upstream)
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
                results.append(query_balance(account, upstream, per_unit))
            continue

        if args.dry_run:
            logger.info("[试运行] 跳过签到")
            results.append({"success": True, "already": False, "message": "试运行", "account": account.get("name", "")})
            success_count += 1
            continue

        result = check_in(account, upstream)
        results.append(result)
        if result["success"]:
            success_count += 1
        else:
            fail_count += 1

    log_blank()
    logger.info("=" * 60)
    if args.query_balance:
        logger.info("余额查询完成:")
        for r in results:
            logger.info("  %s: 💰 %s", r.get("account", "?"), r.get("balance", "未知"))
    else:
        logger.info("签到完成: 成功 %d, 失败 %d", success_count, fail_count)
        for r in results:
            tag = "✔(已签)" if r.get("already") else ("✔" if r["success"] else "✖")
            logger.info("  %s %s: %s", tag, r["account"], r["message"])
    logger.info("=" * 60)

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
