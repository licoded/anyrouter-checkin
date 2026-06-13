#!/usr/bin/env bash
# AnyRouter 部署脚本（在 aliyun 服务器上执行）
#
# 用法：
#   1. 先把代码推到服务器或 git clone
#   2. bash scripts/deploy.sh
#
# 功能：
#   - 检查 python3 / node 依赖
#   - 创建 config/config.json（如不存在则从 example 复制）
#   - 配置 crontab 定时签到（每天北京时间 08:00）
#   - 打印代理服务启动方式

set -e

# 项目根目录（脚本所在目录的上一级）
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=========================================="
echo "  AnyRouter 部署"
echo "  项目目录: $PROJECT_DIR"
echo "=========================================="

# ── 1. 检查依赖 ──
echo ""
echo "[1/4] 检查依赖..."

# 优先使用 uv 管理的 venv (Python 3.12)
if [ -d ".venv" ]; then
    PYBIN="$PROJECT_DIR/.venv/bin/python"
    echo "  ✔ 使用 uv venv: $($PYBIN --version)"
elif command -v python3 &>/dev/null; then
    PYBIN="python3"
    echo "  ✔ 使用系统 python3: $(python3 --version) (建议用 uv)"
else
    echo "✖ 未找到 python，请先装 uv: https://docs.astral.sh/uv/"
    exit 1
fi
export PYBIN

if ! command -v node &>/dev/null; then
    echo "  ✖ 未找到 node（cookie 计算依赖它）"
    echo "    推荐: curl https://get.volta.sh | bash && volta install node@20"
    echo "    或国内镜像: 从 mirrors.aliyun.com/nodejs-release 下载"
    exit 1
fi
echo "  ✔ node: $(node --version)"

if ! command -v git &>/dev/null; then
    echo "✖ 未找到 git"
    exit 1
fi
echo "  ✔ git: $(git --version)"

# ── 2. 配置文件 ──
echo ""
echo "[2/4] 检查配置文件..."

if [ ! -f "config/config.json" ]; then
    cp config/config.example.json config/config.json
    echo "  ⚠ 已从模板创建 config/config.json"
    echo "  ⚠ 请编辑填入你的 session_cookie 和 user_id 后重新运行！"
    echo "     nano config/config.json"
    exit 0
else
    echo "  ✔ config/config.json 已存在"
fi

# ── 3. 测试签到 ──
echo ""
echo "[3/4] 测试签到脚本..."
if $PYBIN src/checkin.py --query-balance >/dev/null 2>&1; then
    echo "  ✔ 签到脚本运行正常"
else
    echo "  ⚠ 签到脚本测试未通过，请检查 config.json 配置"
    echo "  手动测试: $PYBIN src/checkin.py --query-balance -v"
fi

# ── 4. 配置 cron 定时任务 ──
echo ""
echo "[4/4] 配置定时任务（每天北京时间 08:30 签到）..."

# cron 环境的 PATH 极简，需显式包含 volta 的 node 路径；
# 且必须 cd 进项目目录，否则相对路径 config/config.json 找不到
NODE_BIN_DIR="$HOME/.volta/bin"
CRON_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$NODE_BIN_DIR"
# 优先 uv venv 的 python，回退系统 python3
if [ -d "$PROJECT_DIR/.venv" ]; then
    CRON_PY="$PROJECT_DIR/.venv/bin/python"
else
    CRON_PY="/usr/bin/python3"
fi
CRON_CMD="30 8 * * * cd $PROJECT_DIR && PATH=$CRON_PATH $CRON_PY src/checkin.py > /dev/null 2>&1"

# 检查是否已存在
if crontab -l 2>/dev/null | grep -qF "$PROJECT_DIR/src/checkin.py"; then
    echo "  ✔ 定时任务已存在，跳过"
else
    (crontab -l 2>/dev/null; echo "$CRON_CMD") | crontab -
    echo "  ✔ 已添加 cron: $CRON_CMD"
    echo "  (服务器时区 Asia/Shanghai CST, 30 8 = 北京时间 08:30)"
fi

echo ""
echo "=========================================="
echo "  ✅ 部署完成！"
echo "=========================================="
echo ""
echo "常用命令："
echo "  手动签到:     $PYBIN $PROJECT_DIR/src/checkin.py"
echo "  查询余额:     $PYBIN $PROJECT_DIR/src/checkin.py --query-balance"
echo "  启动反向代理: python3 $PROJECT_DIR/src/proxy.py"
echo "  查看日志:     tail -f $PROJECT_DIR/checkin.log"
echo "  查看定时任务: crontab -l"
echo ""
echo "反向代理（给 CC-Switch 用）："
echo "  nohup python3 $PROJECT_DIR/src/proxy.py > proxy.log 2>&1 &"
echo "  CC-Switch 请求地址填: http://<服务器IP>:8000"
