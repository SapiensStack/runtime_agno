#!/bin/bash
# 用环境变量中的 agent 名动态设置 git 提交身份，覆盖 .gitconfig 中的静态值
ensure_local_hosts_entry() {
    if [ -x /app/deps/setup-local-hosts.sh ]; then
        if ! /app/deps/setup-local-hosts.sh; then
            echo "      ❌ 本地 hosts 配置失败"
            exit 1
        fi
    fi
}

ensure_local_hosts_entry

if [ -n "$AGNO_TEAMCHAT_AGENT_NAME" ]; then
    git config --global user.name "$AGNO_TEAMCHAT_AGENT_NAME"
    git config --global user.email "${AGNO_TEAMCHAT_AGENT_NAME}@sabio.local"
fi

# LOG_FILE="${AGNO_LOG_FILE:-/workspace/agno-agent.log}"
# exec python agno_agent.py > "$LOG_FILE" 2>&1
echo "启动 agno-agent..."
# tini -g 将信号发给整个进程组。Bash 在前台 Python 退出后执行 trap，避免提前结束容器。
trap "exit 143" TERM
trap "exit 130" INT
# 常驻模式由容器级进程管理桌面，退出码 75 仅重启 Agent。
if [[ "${AGNO_DESKTOP_ENABLED,,}" =~ ^[[:space:]]*(true|yes|1)[[:space:]]*$ ]]; then
  exec python -m agent.resident
fi
while true; do
  python agno_agent.py
  EXIT_CODE=$?

  if [ "$EXIT_CODE" -ne 75 ]; then
    echo "agno-agent 已退出（exit code: $EXIT_CODE），停止。"
    exit "$EXIT_CODE"
  fi

  echo "收到重启信号（exit code 75），正在重启 agno-agent..."
done
