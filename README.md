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
│   ├── cookie_engine.py   # acw_sc_v2 cookie 计算引擎
│   ├── proxy.py           # 反向代理服务 (CC-Switch 用)
│   └── checkin.py         # 自动签到脚本
├── config/
│   └── config.example.json # 配置模板
├── scripts/
│   └── deploy.sh          # 部署脚本
└── README.md
```

## 参考

- [LINUX DO 原帖](https://linux.do/t/topic/xxxxx) - zhx47
- [GitHub: zhx47/anyrouter](https://github.com/zhx47/anyrouter) - Deno 版本参考
