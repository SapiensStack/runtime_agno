#!/bin/bash
# Configure local hosts entries required by containerized agent runtime.
set -o pipefail

LOCAL_HOSTS_IP="127.0.0.1"
LOCAL_HOSTS_NAME="dev-local.test"

run_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
        return
    fi

    if command -v sudo > /dev/null 2>&1; then
        sudo "$@"
        return
    fi

    echo "      ❌ 当前用户不是 root，且未安装 sudo，无法修改 /etc/hosts"
    exit 1
}

hosts_has_mapping() {
    local ip="$1"
    local host="$2"

    awk -v ip="$ip" -v host="$host" '
        /^[[:space:]]*#/ { next }
        $1 == ip {
            for (i = 2; i <= NF; i++) {
                if ($i == host) {
                    found = 1
                }
            }
        }
        END { exit found ? 0 : 1 }
    ' /etc/hosts
}

main() {
    local ip="$LOCAL_HOSTS_IP"
    local host="$LOCAL_HOSTS_NAME"

    if hosts_has_mapping "$ip" "$host"; then
        return
    fi

    echo "      配置本地 hosts：$ip $host"
    printf "%s\t%s\n" "$ip" "$host" | run_root tee -a /etc/hosts > /dev/null
}

main "$@"
