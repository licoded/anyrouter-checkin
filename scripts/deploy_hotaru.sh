#!/usr/bin/env bash
# HotaruAPI 部署脚本（在 aliyun 服务器上执行）
#
# 用法：
#   1. 先把代码同步到服务器（git pull 或 scp）
#   2. bash scripts/deploy_hotaru.sh
#
# 功能：
#   - 检查 python3 依赖（不需要 node / 不需要 acw）
#   - 确保 ~/.config/hotaru/config.json 存在（cron 兜底配置路径）
#   - (可选) uv tool install，让 hotaru-checkin 命令可用
#   - 测试 --query-balance
#   - 配置 crontab 定时签到（每天北京时间 08:37）
#
# 与 deploy.sh 的区别：无 node 检查、无 CC-Switch 反代、无 http_proxy、cron 分钟错开

set -e

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=========================================="
echo "  HotaruAPI 部署"
echo "  项目目录: $PROJECT_DIR"
echo "=========================================="

# ── 1. 检查依赖 ──
echo ""
echo "[1/5] 检查依赖..."
if [ -d ".venv" ]; then
    PYBIN="$PROJECT_DIR/.venv/bin/python"
    echo "  ✔ 使用 uv venv: $($PYBIN --version)"
elif command -v python3 &>/dev/null; then
    PYBIN="python3"
    echo "  ✔ 使用系统 python3: $(python3 --version) (建议用 uv)"
else
    echo "✖ 未找到 python3"
    exit 1
fi
export PYBIN
echo "  ✔ 无需 node / 无需 acw / 无需代理（HotaruAPI 直连）"

# ── 2. 配置文件（cron 兜底路径 ~/.config/hotaru/config.json）──
echo ""
echo "[2/5] 检查配置文件..."
mkdir -p "$HOME/.config/hotaru"
CRON_CFG="$HOME/.config/hotaru/config.json"
if [ ! -f "$CRON_CFG" ]; then
    if [ -f "config/config_hotaru.json" ]; then
        cp config/config_hotaru.json "$CRON_CFG"
        echo "  ✔ 已从 config/config_hotaru.json 复制到 $CRON_CFG"
    elif [ -f "config/config_hotaru.example.json" ]; then
        cp config/config_hotaru.example.json "$CRON_CFG"
        echo "  ⚠ 已从模板创建 $CRON_CFG"
        echo "  ⚠ 请编辑填入 session_cookie 和 user_id 后重新运行！"
        echo "     nano $CRON_CFG"
        exit 0
    else
        echo "  ✖ 找不到配置模板，请先在项目里建好 config/config_hotaru.example.json"
        exit 1
    fi
else
    echo "  ✔ $CRON_CFG 已存在"
    # 如果项目里的 config 比 cron 里的新（例如刚更新了 cookie），提示同步
    if [ -f "config/config_hotaru.json" ] && \
       [ "config/config_hotaru.json" -nt "$CRON_CFG" ]; then
        echo "  ⚠ 检测到 config/config_hotaru.json 更新，同步到 $CRON_CFG"
        cp config/config_hotaru.json "$CRON_CFG"
    fi
fi

# ── 3. (可选) 安装 uv 工具，注册 hotaru-checkin 命令 ──
echo ""
echo "[3/5] 注册 hotaru-checkin 命令（如可用）..."
TOOL_OK=0
if command -v uv &>/dev/null; then
    if uv tool install --force "$PROJECT_DIR" >/dev/null 2>&1; then
        echo "  ✔ uv tool install 完成"
        TOOL_OK=1
    else
        echo "  ⚠ uv tool install 失败（不影响 cron，将用脚本直跑）"
    fi
else
    echo "  · 未找到 uv，跳过（cron 将直接调用 src/checkin_hotaru.py）"
fi
if [ "$TOOL_OK" = "1" ] && command -v hotaru-checkin &>/dev/null; then
    echo "  ✔ hotaru-checkin 可用: $(command -v hotaru-checkin)"
    RUN_CMD="hotaru-checkin"
else
    RUN_CMD="$PYBIN $PROJECT_DIR/src/checkin_hotaru.py"
fi

# ── 4. 测试 ──
echo ""
echo "[4/5] 测试签到脚本（--query-balance）..."
if $PYBIN src/checkin_hotaru.py --query-balance >/dev/null 2>&1; then
    echo "  ✔ 脚本运行正常（session cookie 有效）"
else
    echo "  ⚠ 测试未通过，请检查 $CRON_CFG 的 session_cookie 是否过期"
    echo "    手动测试: $PYBIN src/checkin_hotaru.py --query-balance -v"
    echo "    （cookie 约 29 天过期，见 README 的「cookie 续期」）"
fi

# ── 5. cron 定时任务 ──
echo ""
echo "[5/5] 配置定时任务（每天北京时间 08:37 签到）..."
NODE_BIN_DIR="$HOME/.volta/bin"
CRON_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$HOME/.local/bin:$NODE_BIN_DIR"
# cron 用脚本直跑（最稳，不依赖工具是否装好），cd 进项目目录
CRON_CMD="37 8 * * * cd $PROJECT_DIR && PATH=$CRON_PATH $PYBIN src/checkin_hotaru.py > /dev/null 2>&1"

if crontab -l 2>/dev/null | grep -qF "checkin_hotaru.py"; then
    echo "  ✔ 定时任务已存在，跳过"
else
    (crontab -l 2>/dev/null; echo "$CRON_CMD") | crontab -
    echo "  ✔ 已添加 cron: $CRON_CMD"
    echo "  (服务器时区 Asia/Shanghai CST, 37 8 = 北京时间 08:37；与 Analyzer 08:30 错开)"
fi

echo ""
echo "=========================================="
echo "  ✅ 部署完成！"
echo "=========================================="
echo ""
echo "常用命令："
echo "  手动签到:   $PYBIN $PROJECT_DIR/src/checkin_hotaru.py"
echo "  查询余额:   $PYBIN $PROJECT_DIR/src/checkin_hotaru.py --query-balance"
[ "$TOOL_OK" = "1" ] && echo "  （或用命令: hotaru-checkin / hotaru-checkin -q）"
echo "  查看日志:   tail -f \$HOME/.local/share/hotaru/checkin.log"
echo "  查看定时:   crontab -l | grep hotaru"
echo "  配置文件:   $CRON_CFG"
echo ""
echo "注：HotaruAPI 直连，不需要 CC-Switch 反代，也不需要 7897 代理。"
