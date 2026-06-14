# AnyRouter Check-In

自动处理 `acw_sc_v2` 动态 Cookie，支持自动签到 + CC-Switch 余额查询。

## 功能

| 功能 | 说明 |
|------|------|
| 🔄 反向代理 | 自动计算 `acw_sc_v2` cookie，缓存 30 分钟，支持 CC-Switch 余额查询 |
| ✅ 自动签到 | 多账号签到，每日 $25 额度 |
| 📊 余额查询 | 通过代理查询账户余额 |

## 快速开始

### 1. 配置

复制配置模板并填写你的账号信息：

```bash
cp config/config.example.json config/config.json
```

编辑 `config/config.json`，填入你的 session cookie（从浏览器 F12 → Application → Cookies 中获取 `session` 的值）。

### 2. 运行签到

```bash
python3 src/checkin.py
```

### 3. 启动反向代理（给 CC-Switch 用）

```bash
python3 src/proxy.py
```

然后在 CC-Switch 的配置中，将请求地址设为 `http://localhost:8000`。

### 4. 定时任务

```bash
# 编辑 crontab
crontab -e

# 每天北京时间 08:30 签到（注意：cron 时间取决于服务器时区，下面假设 CST）
# 日志由脚本自动写入 checkin.log，cron 只需丢弃 stdout
30 8 * * * cd /path/to/anyrouter && PATH=/root/.volta/bin:$PATH /path/to/.venv/bin/python src/checkin.py > /dev/null 2>&1
```

## 项目结构

```
├── src/
│   ├── cookie_engine.py    # acw_sc_v2 cookie 计算引擎 (仅 Analyzer 需要)
│   ├── proxy.py            # 反向代理服务 (CC-Switch 用，仅 Analyzer)
│   ├── checkin.py          # Analyzer 自动签到
│   └── checkin_hotaru.py   # HotaruAPI 自动签到 (curl/直连，无 acw 无代理)
├── config/
│   ├── config.example.json      # Analyzer 配置模板
│   └── config_hotaru.example.json # HotaruAPI 配置模板
├── scripts/
│   ├── deploy.sh          # Analyzer 部署脚本
│   └── deploy_hotaru.sh   # HotaruAPI 部署脚本
└── README.md
```

---

## HotaruAPI 签到（curl / 直连版）

HotaruAPI（`hotaruapi.com`）的签到和 Analyzer 完全不同——**不需要 acw_sc_v2、不需要 node、不需要代理**。它就是一个无 body 的 POST，认证只靠 session cookie（已抓包验证，详见下文）。

### 与 Analyzer 的区别（为什么简单很多）

| | Analyzer | HotaruAPI |
|---|---|---|
| 端点 | `POST /api/user/sign_in` | `POST /api/user/checkin` |
| 反爬 | 阿里 WAF，要算 `acw_sc_v2`（Node 沙箱）| 无，直连即可 |
| 代理 | `127.0.0.1:7897`（WAF 需要）| **不需要**（直连 curl 实测 200）|
| CC-Switch | `proxy.py` 反代看余额 | **不需要** |
| 依赖 | python + node | 仅 python（标准库 urllib）|

> 即「代理服务器还需要吗」的答案：HotaruAPI 这条链路**完全不需要**代理。`proxy.py` 只服务 CC-Switch，`7897` 是给 Analyzer 的 WAF 站点用的。

### 配置

```bash
cp config/config_hotaru.example.json config/config_hotaru.json   # 然后填 cookie
```

```json
{
  "accounts": [
    { "name": "主账号", "session_cookie": "<F12→Application→Cookies→session>", "user_id": "16362" }
  ],
  "upstream": "https://hotaruapi.com"
}
```

`session_cookie` 从浏览器 F12 → Application → Cookies 取 `session` 值；`user_id` 是登录后的用户 ID（即请求头 `New-Api-User`）。

### 签到 / 查余额

```bash
python3 src/checkin_hotaru.py                 # 签到
python3 src/checkin_hotaru.py --query-balance # 只查余额
python3 src/checkin_hotaru.py --dry-run -v    # 试运行
```

签到响应 `success:false` + 「今日已签到」属正常（当天已签），exit 0；只有真失败（cookie 过期 / 网络错 / 意外响应）才 exit 1，便于在日志里 grep 出问题。

### 部署 + 定时

```bash
bash scripts/deploy_hotaru.sh
```

脚本会：把配置放到 `~/.config/hotaru/config.json`（cron 兜底路径）、(可选) `uv tool install` 注册 `hotaru-checkin` 命令、自测、加 cron `37 8 * * *`（北京时间 08:37，与 Analyzer 08:30 错开）。

### ⚠️ cookie 续期（约 29 天）

HotaruAPI 的 `session` cookie 约 29 天过期，且**签到响应不 set-cookie**（签到不续期）。过期后 cron 会静默失败（exit 1，看 `~/.local/share/hotaru/checkin.log`）。续期方法：

1. 在 Chrome（或 launchd_qd 那套 headless profile）里重新登录 hotaruapi.com；
2. F12 → Application → Cookies → 复制新的 `session` 值；
3. 更新 `config/config_hotaru.json` 与 `~/.config/hotaru/config.json`，重跑 `bash scripts/deploy_hotaru.sh`（脚本会检测并同步）。

### 抓包结论（接口真相）

点击「立即签到」按钮，前端实际只发：

```
POST https://hotaruapi.com/api/user/checkin   # 无 body
Cookie: session=...    （唯一的认证凭证）
New-Api-User: 16362    （用户 ID，前端注入）
```

- 成功：`{"data":{"checkin_date":"...","quota_awarded":100000000},"message":"签到成功","success":true}`（每次奖励约 $200）
- 已签到：`{"message":"今日已签到","success":false}`（HTTP 仍 200）

所以这套脚本等价于一行 curl，只是套了配置/日志/cron 骨架。

## 参考

- [LINUX DO 原帖](https://linux.do/t/topic/xxxxx) - zhx47
- [GitHub: zhx47/anyrouter](https://github.com/zhx47/anyrouter) - Deno 版本参考
