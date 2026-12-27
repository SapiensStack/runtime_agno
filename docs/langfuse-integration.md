# Langfuse 可观测性集成方案

> 适用于 agno-agent 项目。Langfuse 提供 LLM 专属的链路追踪、cost 统计、latency 分析和 prompt 管理，完全可私有化部署。

---

## 架构说明

```
agno-agent 容器
  └── OpenTelemetry SDK (openlit)
        └── OTLP/HTTP ──► Langfuse 自托管实例 (Docker)
                              ├── Postgres（traces 存储）
                              └── Web UI（http://your-host:3000）
```

agno 官方推荐通过 **OpenTelemetry + OpenLIT** 这条链路上报到 Langfuse，不需要侵入 agent 代码逻辑，启动时初始化一次即可。

---

## 第一步：部署 Langfuse 自托管实例

### 1.1 新建 `docker-compose.langfuse.yml`

在 agno-agent 项目根目录（或独立目录）创建：

```yaml
version: "3.8"

services:
  langfuse-server:
    image: langfuse/langfuse:2
    restart: unless-stopped
    ports:
      - "3000:3000"
    environment:
      DATABASE_URL: postgresql://langfuse:langfuse@langfuse-db:5432/langfuse
      NEXTAUTH_SECRET: "替换为随机字符串，可用 openssl rand -hex 32 生成"
      SALT: "替换为随机字符串，可用 openssl rand -hex 32 生成"
      NEXTAUTH_URL: "http://your-host:3000"   # 改成实际访问地址
      TELEMETRY_ENABLED: "false"              # 关闭 Langfuse 自身统计上报
      LANGFUSE_ENABLE_EXPERIMENTAL_FEATURES: "false"
    depends_on:
      langfuse-db:
        condition: service_healthy

  langfuse-db:
    image: postgres:15
    restart: unless-stopped
    environment:
      POSTGRES_USER: langfuse
      POSTGRES_PASSWORD: langfuse
      POSTGRES_DB: langfuse
    volumes:
      - langfuse_postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U langfuse"]
      interval: 5s
      timeout: 5s
      retries: 10

volumes:
  langfuse_postgres_data:
```

> **如果已经有独立 Postgres 实例**，去掉 `langfuse-db` service，直接把 `DATABASE_URL` 指向现有库并提前建好 `langfuse` 数据库即可。

### 1.2 启动

```bash
docker compose -f docker-compose.langfuse.yml up -d
```

### 1.3 初始化账号

浏览器打开 `http://your-host:3000`，注册第一个账号，创建 Project，进入 **Settings → API Keys**，生成：

- `LANGFUSE_PUBLIC_KEY`（以 `pk-lf-` 开头）
- `LANGFUSE_SECRET_KEY`（以 `sk-lf-` 开头）

记下这两个值，下一步用。

---

## 第二步：agno-agent 侧接入

### 2.1 安装依赖

```bash
pip install openlit
```

同步到 `requirements.txt`：

```
openlit>=1.29.0
```

### 2.2 环境变量

在 `agno-agent` 的 `.env`（或 Docker 环境变量）中加入：

```dotenv
# Langfuse 自托管地址（注意路径 /api/public/otel）
OTEL_EXPORTER_OTLP_ENDPOINT=http://your-host:3000/api/public/otel

# Langfuse API Key（Base64 编码：public_key:secret_key）
# 用下方命令生成：
# echo -n "pk-lf-xxx:sk-lf-xxx" | base64
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic <base64_encoded_keys>

# 应用标识（在 Langfuse UI 里区分来源）
OTEL_SERVICE_NAME=agno-agent
```

> **生成 Base64 Header 的命令：**
> ```bash
> echo -n "pk-lf-你的公钥:sk-lf-你的私钥" | base64
> ```
> 结果填入 `OTEL_EXPORTER_OTLP_HEADERS` 的 `<base64_encoded_keys>` 处。

### 2.3 在代码中初始化 OpenLIT

在 `agno_agent.py` 的顶部 import 区之后，找到全局初始化区块，加入：

```python
import openlit

# 在 main() / run() 最开头调用一次，OTEL 环境变量已由 .env 注入
# disable_metrics=True：Langfuse OTLP 端点不支持 /v1/metrics，否则会持续报 404
openlit.init(disable_metrics=True)
```

具体位置建议放在 `run()` 函数的最开头（在 `init_agent()` 之前）：

```python
async def run() -> None:
    openlit.init(disable_metrics=True)   # ← 加这一行
    await init_agent()
    ...
```

这样所有 agno Agent/LearningMachine 的 LLM 调用都会被自动插桩，无需修改每个 Agent 构造。

---

## 第三步：验证

1. 重启 agno-agent 容器
2. 发一条消息给 agent
3. 打开 Langfuse UI → Traces，应能看到对应的 trace（包含 LLM 调用、tool call、token 消耗、延迟）

---

## 常见问题

### traces 发不到 Langfuse

- 检查 `OTEL_EXPORTER_OTLP_ENDPOINT` 是否可从 agno-agent 容器内访问（docker network 问题）
- 如果 Langfuse 和 agno-agent 在同一 docker-compose 网络，endpoint 改用 service 名：`http://langfuse-server:3000/api/public/otel`
- 检查 Base64 Header 是否有换行（`base64 -w 0` 禁用自动换行）

### 不想上报某些敏感 prompt

Langfuse 支持在 UI 里对 trace 打 mask，也可以在 `openlit.init()` 时传 `disable_instrumentors=["openai"]` 屏蔽特定 provider（但会失去对应的追踪）。

### agno telemetry 已关闭

已在代码中对 `Agent` 和 `LearningMachine` 均设置 `telemetry=False`，不会再往 `os-api.agno.com` 上报任何数据。

---

## 后续可探索

| 功能 | 说明 |
|------|------|
| **Prompt Management** | 在 Langfuse UI 管理 system prompt 版本，通过 SDK 动态拉取，A/B 测试不同 prompt |
| **Evaluations** | 对 trace 打分，接入自动评估流水线 |
| **Cost Dashboard** | 按 model/user/session 统计 token 消耗和费用 |
| **Dataset & Experiments** | 构建 golden dataset，跑回归测试 |


## API Key

public key: pk-lf-84f9e035-79ad-4345-9c26-5213b89504b6
secret key: sk-lf-02f5f49e-5fbb-4ae1-9c56-66f7eccbe36a
host: http://172.26.52.114:3000
