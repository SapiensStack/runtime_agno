# Agno 自定义 Tools 指南

> 基于 agno SDK 源码整理
> 更新时间：2026-05-19

---

## 三种自定义方式

| 方式 | 适用场景 | 复杂度 |
|------|---------|--------|
| **普通函数** | 一次性工具，逻辑简单 | ⭐ 最简单 |
| **Toolkit 类** | 多工具组合，有状态/配置 | ⭐⭐ |
| **MCP 接入** | 已有 MCP Server，直接复用 | ⭐⭐⭐ |

---

## 方式一：普通函数（直接传入）

最简单的方式，直接把函数放进 `tools=[]`：

```python
def get_weather(city: str) -> str:
    """获取指定城市的天气信息。
    
    Args:
        city: 城市名称，例如 'Beijing'
    
    Returns:
        天气描述字符串
    """
    # 实际实现...
    return f"{city}: 晴天 25°C"

agent = Agent(
    tools=[get_weather],
)
```

**关键点：**
- 函数签名就是工具的参数定义，**必须加类型注解**
- **docstring 就是工具描述**，直接影响 LLM 是否调用它，写清楚很重要
- 支持同步和 `async def` 两种

---

## 方式二：`@tool` 装饰器（推荐）

用 `@tool` 装饰器可以精细控制工具行为：

```python
from agno.tools.decorator import tool

@tool(
    name="search_db",           # 工具名（默认取函数名）
    description="在数据库中搜索用户信息",  # 覆盖 docstring
    show_result=True,           # 调用后把结果展示给用户
    stop_after_tool_call=False, # 调用完是否停止（默认继续）
    cache_results=True,         # 缓存结果
    cache_ttl=300,              # 缓存 5 分钟
)
def search_db(keyword: str, limit: int = 10) -> str:
    """搜索数据库"""
    ...
    return result

# async 版本同样支持
@tool
async def fetch_api(url: str) -> str:
    """异步请求外部 API"""
    import httpx
    async with httpx.AsyncClient() as client:
        resp = await client.get(url)
        return resp.text
```

### `@tool` 装饰器完整参数

| 参数 | 类型 | 说明 |
|------|------|------|
| `name` | `str` | 工具名，默认取函数名 |
| `description` | `str` | 工具描述，默认取 docstring |
| `instructions` | `str` | 额外使用说明，注入 system prompt |
| `show_result` | `bool` | 调用后展示结果给用户 |
| `stop_after_tool_call` | `bool` | 调用后停止 agent 循环（设为 True 时自动开启 show_result） |
| `requires_confirmation` | `bool` | 执行前需人类确认（HITL） |
| `requires_user_input` | `bool` | 执行前需用户提供额外输入 |
| `external_execution` | `bool` | 工具在 agent 外部执行（如客户端执行） |
| `cache_results` | `bool` | 开启结果缓存 |
| `cache_ttl` | `int` | 缓存有效期（秒），默认 3600 |
| `cache_dir` | `str` | 缓存目录 |
| `pre_hook` | `Callable` | 工具执行前的钩子 |
| `post_hook` | `Callable` | 工具执行后的钩子 |

> ⚠️ `requires_confirmation`、`requires_user_input`、`external_execution` 三者互斥，只能设一个

---

## 方式三：继承 `Toolkit` 类（有状态/多工具组合）

适合封装有配置、有状态、有多个相关工具的场景：

```python
from agno.tools import Toolkit

class TeamchatTools(Toolkit):
    def __init__(self, server_url: str, token: str):
        super().__init__(name="teamchat_tools")
        self.server_url = server_url
        self.token = token
        # 注册方法为工具（自动扫描非下划线开头的方法）
        self.register(self.send_message)
        self.register(self.get_members)
    
    def send_message(self, to: str, content: str, kind: str = "direct") -> str:
        """通过 TeamChat 发送消息。
        
        Args:
            to: 接收方 ID（私聊为用户 ID，群聊为群组 ID）
            content: 消息内容
            kind: 消息类型，'direct' 或 'group'
        """
        import httpx
        resp = httpx.post(
            f"{self.server_url}/api/messages",
            headers={"Authorization": f"Bearer {self.token}"},
            json={"kind": kind, "to": to, "content": content},
        )
        return "发送成功" if resp.status_code == 200 else f"发送失败: {resp.text}"
    
    def get_members(self) -> str:
        """获取团队成员列表。"""
        import httpx
        resp = httpx.get(
            f"{self.server_url}/api/members",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        return resp.text

# 使用
agent = Agent(
    tools=[TeamchatTools(server_url="http://localhost:3100", token="xxx")],
)
```

### 工具自动注册规则

继承 `Toolkit` 后，默认会自动扫描类中所有**非下划线开头**的方法并注册为工具（`auto_register=True`）。也可以手动控制：

```python
class MyTools(Toolkit):
    def __init__(self):
        super().__init__(
            name="my_tools",
            auto_register=False,             # 关闭自动注册
            include_tools=["tool_a"],        # 只暴露这些工具
            exclude_tools=["internal_tool"], # 排除这些工具
        )
        self.register(self.tool_a)
```

---

## 方式四：MCP 接入（`MCPTools`）✅ 完整支持

Agno 原生支持 MCP，通过 `MCPTools` 接入任意 MCP Server：

### 支持三种连接方式

#### 1. stdio（本地命令行进程，最常用）

```python
from agno.tools.mcp import MCPTools

# 方式A：直接传命令字符串
agent = Agent(
    tools=[MCPTools(command="uvx mcp-server-git --repository /path/to/repo")],
)

# 方式B：上下文管理器（推荐，生命周期更清晰）
async def main():
    async with MCPTools(command="npx -y @modelcontextprotocol/server-filesystem /tmp") as mcp:
        agent = Agent(tools=[mcp])
        await agent.arun("列出 /tmp 目录下的文件")
```

#### 2. SSE（HTTP Server-Sent Events）

```python
async with MCPTools(
    url="http://localhost:8080/sse",
    transport="sse",
) as mcp:
    agent = Agent(tools=[mcp])
```

#### 3. Streamable HTTP（新标准，默认当 url 存在时使用）

```python
async with MCPTools(
    url="http://localhost:8080/mcp",
    transport="streamable-http",
) as mcp:
    agent = Agent(tools=[mcp])
```

### `MCPTools` 常用参数

| 参数 | 说明 |
|------|------|
| `command` | stdio 模式：启动 MCP Server 的命令（如 `uvx mcp-server-git`） |
| `url` | HTTP 模式：MCP Server 的 URL |
| `transport` | `"stdio"` / `"sse"` / `"streamable-http"` |
| `env` | 传给 Server 进程的环境变量 dict |
| `include_tools` | 只暴露部分工具（list of tool names） |
| `exclude_tools` | 排除部分工具 |
| `tool_name_prefix` | 给所有工具名加前缀，避免冲突（如 `"git_"`） |
| `timeout_seconds` | 连接超时，默认 10s |
| `refresh_connection` | 每次 run 时刷新连接，默认 False |

### 多个 MCP Server 同时接入

```python
from agno.tools.mcp import MultiMCPTools

async with MultiMCPTools(
    commands=[
        "uvx mcp-server-git --repository /repo",
        "npx -y @modelcontextprotocol/server-filesystem /data",
    ]
) as mcp:
    agent = Agent(tools=[mcp])
```

### 实际示例：接入文件系统 MCP

```python
import asyncio
from agno.agent import Agent
from agno.tools.mcp import MCPTools

async def main():
    async with MCPTools(
        command="npx -y @modelcontextprotocol/server-filesystem /home/yangxu",
        include_tools=["read_file", "list_directory", "write_file"],
    ) as mcp:
        agent = Agent(
            model="anthropic:claude-sonnet-4-6",
            tools=[mcp],
        )
        await agent.aprint_response("读取 /home/yangxu/README.md 的内容")

asyncio.run(main())
```

---

## CLI 工具支持

**Agno 没有专门的"CLI 工具"类型**，但通过以下方式完全支持调用命令行工具：

### 方案 A：`ShellTools`（直接）

```python
from agno.tools.shell import ShellTools

agent = Agent(
    tools=[ShellTools()],  # 给 agent 一个 run_shell_command 工具
)
# agent 可以执行任意 shell 命令
```

### 方案 B：封装成自定义工具

```python
import subprocess

def run_cli_tool(command: str, args: list[str]) -> str:
    """运行指定的 CLI 工具并返回输出。
    
    Args:
        command: CLI 工具名称，如 'git', 'docker', 'kubectl'
        args: 参数列表，如 ['log', '--oneline', '-10']
    """
    result = subprocess.run(
        [command] + args,
        capture_output=True, text=True, timeout=30
    )
    if result.returncode != 0:
        return f"错误: {result.stderr}"
    return result.stdout

agent = Agent(tools=[run_cli_tool])
```

### 方案 C：通过 MCP 接入 CLI 工具（推荐）

很多 CLI 工具都有对应的 MCP Server，可以直接通过 MCP 接入：

```python
# git
MCPTools(command="uvx mcp-server-git --repository /path/to/repo")

# 文件系统
MCPTools(command="npx -y @modelcontextprotocol/server-filesystem /path")

# SQLite
MCPTools(command="uvx mcp-server-sqlite --db-path /path/to/db.sqlite")

# Postgres
MCPTools(command="npx -y @modelcontextprotocol/server-postgres postgresql://user:pass@host/db")

# GitHub CLI
MCPTools(command="npx -y @modelcontextprotocol/server-github", env={"GITHUB_TOKEN": "xxx"})
```

---

## 高级特性

### 结果缓存

```python
@tool(cache_results=True, cache_ttl=600)
def expensive_query(keyword: str) -> str:
    """查询耗时的外部 API（结果缓存 10 分钟）"""
    ...
```

### 人工确认（HITL）

```python
@tool(requires_confirmation=True)
def delete_file(path: str) -> str:
    """删除文件（执行前需要用户确认）"""
    import os
    os.remove(path)
    return f"已删除: {path}"
```

### 工具执行钩子

```python
def log_before(func_name: str, args: dict):
    print(f"[工具调用] {func_name}: {args}")

def log_after(func_name: str, result: str):
    print(f"[工具结果] {func_name}: {result[:100]}")

@tool(pre_hook=log_before, post_hook=log_after)
def my_tool(query: str) -> str:
    """带日志钩子的工具"""
    ...
```

### RunContext：工具访问 Agent 上下文

工具函数可以通过 `RunContext` 拿到当前 agent 的上下文信息：

```python
from agno.run import RunContext

def context_aware_tool(query: str, run_context: RunContext) -> str:
    """访问 agent 运行上下文的工具"""
    session_id = run_context.session_id
    user_id = run_context.user_id
    # 可以访问 agent、messages 等
    return f"session={session_id}, user={user_id}, query={query}"
```

> 注意：`RunContext` 参数会被 Agno 自动注入，不会出现在工具的 JSON Schema 中

---

## 总结

```
自定义工具选型
├── 简单函数  →  直接传 def/async def，写好 docstring
├── 多工具组合 →  继承 Toolkit，统一管理
├── MCP Server →  MCPTools(command=...) 或 MCPTools(url=...)
└── CLI 工具
    ├── 任意命令  →  ShellTools 或封装 subprocess
    └── 有 MCP 支持的 CLI  →  MCPTools 接入
```

**依赖安装：**
```bash
pip install mcp  # MCP 支持必须安装
```
