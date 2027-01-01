ARG BASE_IMAGE=python:3.12-slim-bookworm
FROM ${BASE_IMAGE}

ARG GLAB_VERSION=1.108.0

WORKDIR /app

# 安装系统依赖
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        curl \
        git \
        openssh-client \
        unzip \
        zip \
        wget \
        build-essential \
        psmisc \
        tini \
        ca-certificates \
        xvfb x11vnc xauth \
        openbox tint2 dbus-x11 xdotool x11-utils \
        libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
        libxcb-render-util0 libxcb-xkb1 libxkbcommon-x11-0 \
        fonts-noto-cjk \
        gnupg \
        pkg-config \
        jq \
        vim \
        iputils-ping \
        dnsutils \
        netcat-openbsd \
        telnet \
        iproute2 \
        net-tools \
        lsof \
        tree \
        less \
        rsync \
        procps \
        tzdata && \
    rm -rf /var/lib/apt/lists/*

RUN install -d -m 1777 /tmp/.X11-unix && useradd -r -M -s /usr/sbin/nologin sabio-browser

# 安装 Node.js 22.x
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && \
    apt-get update && \
    apt-get install -y nodejs && \
    rm -rf /var/lib/apt/lists/*

# 安装 pnpm 和 pm2
RUN npm install -g pnpm pm2

# 安装 playwright-cli、Playwright 测试包、Midscene 视觉自动化工具、LarkSuite CLI 及 Chrome 浏览器（供 E2E 测试 Agent 使用）
RUN npm install -g \
        @playwright/cli@0.1.27 \
        playwright@1.66.1 \
        @playwright/test@1.66.1 \
        puppeteer@24.6.0 \
        @midscene/cli@1.12.2 \
        @midscene/web@1.12.2 \
        @midscene/test@1.12.2 \
        @larksuite/cli@latest
RUN npx playwright install chrome --with-deps

# 让 Agent 在常用工作目录及其子目录能直接解析全局安装的 Midscene/Playwright SDK 包。
ENV NODE_PATH=/usr/lib/node_modules
ENV PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome
ENV PATH="/root/.local/bin:${PATH}"
RUN mkdir -p /app /root \
    && ln -sfn /usr/lib/node_modules /app/node_modules \
    && ln -sfn /usr/lib/node_modules /root/node_modules

# 安装 GitLab CLI
RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in \
      amd64|arm64|386) glab_arch="$arch" ;; \
      *) echo "Unsupported architecture for glab: $arch" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/glab.deb \
      "https://gitlab.com/gitlab-org/cli/-/releases/v${GLAB_VERSION}/downloads/glab_${GLAB_VERSION}_linux_${glab_arch}.deb"; \
    apt-get update; \
    apt-get install -y --no-install-recommends /tmp/glab.deb; \
    rm -f /tmp/glab.deb; \
    rm -rf /var/lib/apt/lists/*

# Python依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 环境依赖
COPY .deps/root /tmp/sabio-root
COPY setup-local-hosts.sh /app/deps/setup-local-hosts.sh
RUN chmod +x /app/deps/setup-local-hosts.sh
RUN set -eux; \
    if [ -f /tmp/sabio-root/.bashrc ]; then \
        mv /tmp/sabio-root/.bashrc /root/.sabio-agent.bashrc; \
    fi; \
    cp -a /tmp/sabio-root/. /root/; \
    rm -rf /tmp/sabio-root; \
    touch /root/.bashrc; \
    if ! grep -qxF '[ -f /root/.sabio-agent.bashrc ] && source /root/.sabio-agent.bashrc' /root/.bashrc; then \
        printf '\n# Sabio agent shell config\n[ -f /root/.sabio-agent.bashrc ] && source /root/.sabio-agent.bashrc\n' >> /root/.bashrc; \
    fi

ENV TZ=Asia/Shanghai
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone

# 应用代码
COPY . .

# entrypoint：启动时动态注入 git user.name / user.email
RUN chmod +x /app/start.sh

# 验证环境（可选）
RUN tini --version && \
    python --version && \
    node --version && \
    npm --version && \
    pnpm --version && \
    midscene --version && \
    midscene-web --version && \
    command -v openbox && command -v tint2 && command -v xdotool && command -v Xvfb && command -v xauth && command -v x11vnc && \
    python -I -c "from Xlib import display; from PIL import Image" && \
    node --check agent/desktop.cjs && \
    command -v midscene-test && \
    pm2 --version

# 向 start.sh 和同组的 Python 进程转发停止信号，并回收孤儿进程。
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/app/start.sh"]
