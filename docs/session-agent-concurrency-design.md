# Session Agent 并发优化方案

## 1. 背景

当前进程只创建一个全局 Agno `Agent`，所有 session 共享该实例。`Agent` 在一次 run 中会修改或使用 `model`、`tools`、hooks、`additional_context` 等运行态，因此不同 session 并发执行时存在状态竞争。

线上已出现工具执行成功后，下一次模型请求中的 `tool_result` 无法匹配前一条 `tool_use`，模型服务返回以下错误：

```text
unexpected tool_use_id found in tool_result blocks
Each tool_result block must have a corresponding tool_use block in the previous message
```

当前使用全局 Agent run lock 串行化所有 session，能够避免状态竞争，但会让慢模型或慢工具阻塞其他 session。本方案用于恢复安全的跨 session 并发。

## 2. 目标

- 每个活跃 session 使用独立的 Agent 运行态。
- 相同 session 继续严格串行，并保留新消息打断当前 run 的能力。
- 不同 session 可以并发执行模型请求和工具调用。
- Agent、MCP 连接及后台任务能够安全回收。
- 通过全局并发上限控制 LLM、MCP、数据库和进程资源压力。
- runtime config 更新后，旧 Agent 实例能够失效并重建。

## 3. 非目标

- 本阶段不实现跨 Pod 的分布式 session Agent 缓存。
- 本阶段不直接共享已连接的 MCPTools 实例。
- 本阶段不修改历史消息的数据模型和 session ID 规则。
- 本阶段不依赖 `Agent.deep_copy()` 实现隔离。

## 4. 方案概述

采用以下结构：

```text
RuntimeConfig / AgentFactory
              |
              v
      SessionAgentManager
       |       |       |
       v       v       v
    Agent A  Agent B  Agent C
    sessionA sessionB sessionC
```

- `AgentFactory` 保存不可变运行配置，并负责创建完整、独立的 Agent。
- `SessionAgentManager` 按 `session_id` 缓存和管理 Agent 实例。
- 每个 session Agent 独立持有 Agent 可变运行态、hooks 和上下文。
- model、MCPTools 和 Skills 是否共享，需要按并发安全性、连接成本和资源回收能力分别验证。
- PostgreSQL 连接池和只读配置可以安全共享。
- 每个 session 继续使用现有 session worker 串行调度。
- 不同 session 的 run 通过全局 semaphore 限制最大并发数。

## 5. 为什么不能直接使用 Agent.deep_copy

Agno 当前的 `Agent.deep_copy()` 默认按引用共享以下对象：

- `model`
- `reasoning_model`
- `parser_model`
- `output_model`
- `db`
- `skills`
- `compression_manager`
- 部分 manager

同时，MCPTools 也会被显式按引用共享，以保留其连接。因此直接复制 Agent 可以隔离 Agent 自身的大部分可变状态，但不能证明共享 model、MCPTools 和 manager 一定满足当前自定义运行时的并发要求。

项目实施时可优先使用 Agno 的 fresh Agent/Factory 思路隔离 Agent 状态，再通过并发测试决定 model、MCPTools 和 Skills 的共享边界。不能在未经验证时假设所有重资源都支持并发，也不应无条件为每个 session 复制全部重资源。

### 5.1 与 Agno 官方实现的关系

Agno AgentOS 在处理 run 请求时使用 `create_fresh=True`，通过 `Agent.deep_copy()` 或 `AgentFactory` 为请求创建 fresh Agent，目标是避免并发请求污染共享 Agent 状态。

官方 fresh Agent 的默认边界是：

- 隔离 Agent 自身的可变状态。
- 共享 DB、model、MCPTools、Skills 等重资源。
- fresh Agent 保留原业务 Agent ID。
- 默认按 run 创建 fresh Agent，而不是按 session 长期缓存实例。

因此，本方案中“并发请求不能直接使用同一个 Agent 对象”的方向与 Agno 官方实践一致；“每 session 缓存 Agent、使用 TTL/LRU、显式全局限流”是针对 TeamChat 长会话运行方式增加的项目侧设计，并非 Agno 官方规定。

model 和 MCPTools 是否独立也不是 Agno 官方的默认推荐。项目侧应按以下顺序决策：

1. fresh Agent 隔离 Agent 自身运行态。
2. 默认共享 DB。
3. 对共享 model、MCPTools 和 Skills 进行并发与取消测试。
4. 只对确认存在状态竞争或取消传播问题的资源改为 session 独立实例。
5. 如果采用独立实例，必须同步实现连接关闭、容量限制和空闲回收。

### 5.2 相同 AGENT_ID 的多实例语义

多个 session Agent 使用相同的 `AGENT_ID` 是可行且符合 fresh Agent 语义的。需要区分：

- `AGENT_ID`：Agent 的业务身份和配置身份。
- `session_id`：具体会话身份。
- `run_id`：单次执行身份。
- `user_id`：session 数据访问和历史搜索的用户边界。

多个实例应继续使用：

```python
Agent(id=AGENT_ID, name=AGENT_NAME, ...)
```

每次 `arun()` 必须显式传入正确的 `session_id` 和 `user_id`。相同 session 仍必须串行，不能由两个实例同时更新同一 session。

不应将 Agent ID 改为 `AGENT_ID:session_id`，否则会造成以下问题：

- 数据库和注册中心将每个 session 视为不同 Agent。
- 工具上报、配置加载、权限和历史查询可能失效。
- 管理后台产生大量动态 Agent。
- 指标标签出现高基数。
- session 标识可能通过 Agent ID 泄露。

建议额外生成只用于进程日志的 `instance_id`，但不写入业务 Agent ID：

```text
agent_id=project_manager session_id=group:xxx run_id=xxx instance_id=7f31a4c2
```

需要检查所有自定义缓存、取消逻辑和指标聚合，避免只使用 `agent.id` 作为运行实例或 run 的唯一键。

## 6. 组件设计

### 6.1 AgentFactory

建议将当前 `init_agent()` 拆分为以下职责：

```python
class AgentFactory:
    def __init__(self, runtime_config: AgentRuntimeConfig, runtime_version: str): ...

    async def create(self, session_id: str) -> Agent: ...

    async def close(self, agent: Agent) -> None: ...
```

`create()` 每次必须创建以下独立对象：

- Agent 本体。
- hooks、`additional_context` 和其他 run 可变状态。
- 会被 run 修改的普通 Toolkit、Function 或 manager。

以下对象允许共享：

- `PostgresDb` 及其底层连接池。
- 不可变 `AgentRuntimeConfig`。
- Skills 的只读定义和路径元数据。
- 通过并发测试的 model client、MCPTools 和无状态 Toolkit。

以下对象需要验证后决定共享或独立：

- model client 及其 HTTP 连接池。
- MCPTools 及其 MCP session client。
- Skills 实例及其懒加载缓存。
- Memory、summary、compression、learning 等 manager。
- 自定义 Toolkit 内部持有的 client 和可变缓存。

Agent 的业务 `id` 继续使用 `AGENT_ID`，不能改为 `session_id`。session 隔离仍通过 `arun(session_id=..., user_id=...)` 完成，避免影响历史查询、工具上报和数据库归属。

### 6.1.1 当前 Agent 构造参数在多实例下的变化

当前 `agent/builder.py` 中的构造参数不会因为多实例而天然失效，但部分参数会从进程级使用变成每实例或每 run 生效，其成本和实际作用需要重新确认。

| 参数 | 多实例后的实际表现 | 调整建议 |
| --- | --- | --- |
| `name=AGENT_NAME` | 所有实例名称相同，正常生效 | 保留 |
| `id=AGENT_ID` | 所有实例业务身份相同，历史由 `session_id` 隔离 | 保留 |
| `model=_build_model(...)` | 若工厂每次调用，会为每个 session 创建模型 client 和连接池 | 优先验证共享 client；独立时必须实现关闭 |
| `role=role` | 每实例使用相同角色文本 | 保留 |
| `instructions=instructions` | 正常生效，但共享可变 list 可能被意外修改 | 每实例传入 `list(instructions)` |
| `additional_context=...` | 可实现 session 独立 learning context，避免串 session | 必须保持实例独立，不能修改模板 Agent |
| `add_name_to_context=True` | 每次 run 都向 system message 加入相同名称 | 保留 |
| `add_datetime_to_context=True` | 时间在每次构建 system message 时计算，不是 Agent 创建时间 | 保留 |
| `add_location_to_context=True` | 每次 run 解析容器位置，并非业务用户位置 | 无业务需求时建议关闭或改固定上下文 |
| `tools=tools` | 重新构建会复制 Toolkit/MCPTools，并增加连接和冷启动成本 | 按工具并发安全性分类 |
| `skills=skills_obj` | 每实例加载可能重复扫描文件、构建缓存和上报使用情况 | 启动时加载元数据一次，验证实例共享安全性 |
| `db=get_db()` | 多 Agent 共享同一 DB/连接池 | 保留共享 |
| `add_history_to_context=True` | 每次 run 根据显式 `session_id` 读取对应历史 | 保留 |
| `num_history_runs=...` | 限制当前 session 注入的历史 run 数 | 保留 |
| `max_tool_calls_from_history=0` | 过滤历史工具调用和结果，不影响本轮工具调用 | 保留并验证成对过滤 |
| `search_past_sessions=True` | 注册历史搜索工具，不会自动执行搜索 | 根据业务需要决定 |
| `num_past_sessions_to_search=...` | 只影响历史搜索工具返回的 session 数 | 保留 |
| `num_past_session_runs_in_search=...` | 只影响历史搜索预览中的 run 数 | 保留 |
| `debug_mode=DEBUG_MODE` | 初始化时可能调整进程级日志等级，不是真正实例级配置 | 作为进程级配置统一设置 |
| `telemetry=False` | 每实例关闭 Agno telemetry | 保留 |
| `read_chat_history=True` | 每次 run 为当前 session 注册聊天历史工具 | 业务需要时保留 |
| `store_history_messages=False` | 不把注入的历史消息重复存进当前 RunOutput | 保留 |
| `store_tool_messages=True` | 保存工具调用消息，支持历史恢复和排障 | 保留 |
| `compress_tool_results=False` | 每实例均不压缩工具结果 | 保留 |
| `read_tool_call_history=True` | 注册读取工具调用历史的内置工具，当前确实有效 | 修正现有错误注释，按业务需要决定 |

需要重点澄清以下参数预期：

1. `read_tool_call_history=True` 当前有效，因为 `store_tool_messages=True`。它的作用是注册查询历史工具调用的内置工具，不是自动注入工具消息。现有“`store_tool_messages` 为 false”的代码注释与实际配置不一致。
2. `search_past_sessions=True` 只给模型提供 `search_past_sessions` 和 `read_past_session` 工具，是否调用由模型决定。搜索使用 `user_id` 作为边界；当前群聊将 group ID 作为 `user_id`，因此不是跨所有群聊的全局历史搜索。
3. `add_location_to_context=True` 获取的是运行容器或出口 IP 的近似位置，不是消息发送者位置。在 Kubernetes 中可能不准确或为空。
4. `add_datetime_to_context=True` 在每次 run 构建 system message 时取当前时间，多实例缓存不会导致时间停留在 Agent 创建时刻。

### 6.1.2 必须保持启动级的行为

拆分 AgentFactory 时，以下行为不能随每个 session Agent 重复执行：

- runtime config 拉取。
- 数据库创建和连接池初始化。
- 工具能力上报。
- MCP 服务全量连通性探测。
- 全局日志等级配置。
- learning consumer 初始化。
- session runs 后台裁剪任务。

建议将生命周期明确拆成：

1. 启动级资源准备和能力上报。
2. session Agent 构造。
3. session Agent 资源关闭。
4. 进程级共享资源关闭。

如果每个 session 都重新执行当前 `build_tool_instances()`，会重复探测 MCP 服务并增加冷启动延迟。应将“配置解析和健康探测”与“工具实例化和连接”拆开。

### 6.2 SessionAgentManager

建议新增 `agent/manager.py`：

```python
@dataclass
class SessionAgentEntry:
    agent: Agent
    last_access_at: float
    active_runs: int = 0


class SessionAgentManager:
    async def acquire(self, session_id: str) -> Agent: ...
    async def release(self, session_id: str) -> None: ...
    async def remove(self, session_id: str) -> None: ...
    async def evict_idle(self) -> int: ...
    async def shutdown(self) -> None: ...
```

内部状态包括：

- `_agents: dict[str, SessionAgentEntry]`
- `_create_locks: dict[str, asyncio.Lock]`
- `_manager_lock: asyncio.Lock`
- `_run_semaphore: asyncio.Semaphore`
- `_cleanup_task: asyncio.Task | None`

`acquire()` 必须通过 session 级创建锁保证同一 session 不会同时创建两个 Agent。

`release()` 只减少引用计数和更新时间，不能直接关闭 Agent。

`remove()` 和空闲回收只能处理 `active_runs == 0` 的实例。

### 6.3 调用链调整

当前 `process_messages()` 使用全局 `get_agent()`，应调整为：

```python
async with session_agent_manager.run(session_id) as agent:
    async for event in agent.arun(...):
        ...
```

建议由 manager 提供 async context manager，统一保证：

- 获取或创建 session Agent。
- 获取全局并发 semaphore。
- 增加 `active_runs`。
- run 完成、异常或取消后释放资源计数。
- 更新最后访问时间。

`record_messages()` 和 `_upsert_run_to_session()` 不应依赖任意 session Agent，只应使用共享 DB、`AGENT_ID` 和 `AGENT_NAME`。这样静默记录历史不需要创建或唤醒 session Agent。

### 6.4 MCP 生命周期

项目侧保守方案是第一阶段每个 session Agent 创建独立 MCPTools 实例，但这不是 Agno 官方默认做法。更节省资源的实施顺序是先验证共享 MCPTools 的并发、取消和关闭语义；验证不通过时再启用独立实例。

采用独立 MCPTools 时：

- Agent 创建时构建并连接 MCPTools。
- Agent 空闲回收或进程退出时关闭对应 MCPTools。
- `x-source-session-id` 继续由 `ContextVar` 动态注入。
- 创建失败时回滚本轮已连接的 MCPTools。
- 关闭操作按连接逆序执行，单个关闭失败不能阻塞其他资源清理。

在完成测试前，不能直接假设当前进程级 `_managed_mcp_tools` 可以被多个 Agent 安全并发使用，因为共享的 MCPTools 持有连接、session client 和初始化状态。反过来，也不能在未评估容量前无条件改为每 session 独立连接。

后续如果独立连接成本过高，可以单独设计 MCP 请求级无状态客户端或并发安全连接池，但必须由 MCP 层提供明确的并发语义。

### 6.5 缓存与回收

建议增加配置：

```text
AGNO_SESSION_AGENT_IDLE_TTL=1800
AGNO_SESSION_AGENT_MAX_SIZE=100
AGNO_MAX_CONCURRENT_RUNS=8
AGNO_SESSION_AGENT_CLEANUP_INTERVAL=60
AGNO_SESSION_AGENT_CREATE_CONCURRENCY=4
```

回收条件：

- `active_runs == 0`。
- 空闲时间超过 TTL，或者缓存超过最大容量。
- 当前没有正在执行的 session worker run。

容量达到上限时：

1. 优先回收超过 TTL 的实例。
2. 再按 LRU 回收最久未使用且非活跃的实例。
3. 如果所有实例都活跃，则新 session 等待或返回明确的容量错误，不能关闭活跃实例。

进程关闭顺序：

1. 停止接收新消息。
2. 取消并等待 session workers。
3. 停止 Agent 清理任务。
4. 关闭全部 session Agents 和 MCP 连接。
5. 关闭共享 DB、HTTP 和 TeamChat 客户端。

### 6.6 全局并发控制

恢复跨 session 并发后，必须保留全局并发上限：

```python
run_semaphore = asyncio.Semaphore(MAX_CONCURRENT_RUNS)
```

该限制用于保护：

- LLM 服务并发额度和速率限制。
- MCP 服务连接和请求容量。
- PostgreSQL 连接池。
- 进程 CPU、内存和文件描述符。

建议灰度阶段从 `2` 开始，稳定后逐步调整到 `4` 或 `8`，不能直接开放无限并发。

## 7. 副作用与风险

### 7.1 内存增长

每个活跃 session 都持有 Agent、模型客户端、工具定义、上下文和可能的缓存。活跃 session 数量增长时，内存占用近似线性增长。

缓解措施：

- 设置 TTL 和最大缓存容量。
- 记录单 Agent 平均内存占用。
- 达到容量时执行 LRU，而不是无限创建。

### 7.2 MCP 连接数增长

每个 session 独立 MCPTools 时，连接数大致为：

```text
活跃 session 数 × 每个 Agent 的 MCP 服务数
```

这是本方案最大的资源风险，可能触发 MCP 服务端连接上限或文件描述符耗尽。

缓解措施：

- 实施前确认各 MCP 服务连接上限。
- 严格限制 session Agent 最大数量。
- 缩短不活跃 Agent 的 TTL。
- 对 Agent 创建和 MCP 建连增加独立 semaphore。
- 长期建设 MCP 连接池或请求级无状态客户端。

### 7.3 冷启动延迟

首次访问或 Agent 被回收后的 session，需要重新创建模型、工具并建立 MCP 连接，首个响应会变慢。

缓解措施：

- 缓存最近活跃 session。
- MCP 连接并行建立时设置并发上限。
- 记录 Agent 创建和各 MCP 建连耗时。

### 7.4 外部服务压力增加

不同 session 恢复并发后，LLM、MCP 和数据库请求会同时增加。定时任务集中触发时可能产生明显尖峰。

缓解措施：

- 使用全局 run semaphore。
- 为 LLM 和 MCP 设置超时、重试及速率限制。
- 对定时任务增加抖动或错峰。

### 7.5 资源回收复杂度增加

Agent 可能处于创建中、执行中、等待取消或关闭中。错误回收会关闭正在使用的 MCP 连接。

缓解措施：

- 使用 `active_runs` 引用计数。
- 所有 acquire/release 使用 async context manager。
- 只回收 `active_runs == 0` 的实例。
- 创建、关闭和回收必须具备幂等性。

### 7.6 配置更新一致性

缓存中的 Agent 不会自动获得新的 prompt、工具或模型配置。

缓解措施：

- 为 runtime config 增加版本号。
- `SessionAgentEntry` 保存创建时配置版本。
- 获取 Agent 时发现版本不一致则标记旧实例待回收。
- 活跃 run 完成后再关闭旧实例，不能中途替换。

### 7.7 数据库并发增加

不同 session 会并发读写数据库。虽然 session ID 不同，但连接池容量和数据库负载会上升。

缓解措施：

- 相同 session 继续通过 session worker 串行。
- 调整数据库连接池容量和超时。
- 监控连接池等待、事务耗时和失败率。

### 7.8 排障复杂度增加

并发恢复后，日志交错会更明显，资源泄漏和实例重建问题更难定位。

缓解措施：

- 所有 Agent 生命周期日志包含 `session_id`、实例标识和配置版本。
- 记录缓存命中、创建、回收、关闭及回收原因。
- 指标区分活跃实例数、活跃 run 数、排队数和 MCP 连接数。

### 7.9 多 Pod 资源倍增

缓存和连接均为进程内资源。多个 Pod 会分别维护 session Agent，整体容量等于单 Pod 配置乘以 Pod 数量。

缓解措施：

- 容量配置按 Pod 数量折算。
- 尽量保证同一 session 路由到固定 Pod。
- 扩容时同步评估 MCP 和数据库总连接数。

## 8. 实施步骤

### 阶段一：工厂与 Manager

1. 提取 Agent 创建函数，禁止从运行中的 Agent 复制。
2. 新增 `SessionAgentManager`、entry 和生命周期 context manager。
3. 增加 session 级创建锁和全局创建并发限制。
4. 编写缓存命中、重复创建、异常回滚和取消测试。

### 阶段二：调用链迁移

1. `process_messages()` 根据 `session_id` 获取 Agent。
2. 将 learning context 只写入当前 session Agent。
3. 将 hooks 只绑定到当前 session Agent。
4. 将历史静默写入逻辑从 Agent 单例中解耦。
5. 保留当前全局锁作为灰度开关，不立即删除。

### 阶段三：共享重资源并发验证

1. 验证共享 model client 的并发请求、取消和异常恢复。
2. 验证共享 MCPTools 的并发调用、ContextVar header、取消和关闭语义。
3. 验证 Skills、Toolkit 和 manager 是否存在跨 Agent 可变状态。
4. 对验证不通过的资源改为 session 独立实例，并实现创建失败回滚和关闭。
5. 增加 MCP 连接数、建连耗时和关闭失败指标。

### 阶段四：回收与限流

1. 加入 TTL、LRU 和最大实例数。
2. 加入全局 run semaphore。
3. 加入后台回收任务及进程关闭清理。
4. 增加配置版本失效机制。

### 阶段五：灰度

1. 初始设置 `AGNO_MAX_CONCURRENT_RUNS=2`。
2. 观察工具消息错配、模型 400、MCP 连接数和内存。
3. 稳定后逐步调整到 `4` 或 `8`。
4. 确认无共享状态问题后移除全局 Agent run lock。

## 9. 测试方案

### 单元测试

- 同一 session 并发 acquire 只创建一个 Agent。
- 不同 session 获得不同 Agent，且 hooks、上下文和 Agent 可变状态互不影响。
- 共享 model/MCPTools 时通过并发、取消和异常恢复测试；独立时验证实例和连接确实不同。
- DB 连接池按预期共享。
- learning context 和 hooks 不跨 session。
- 等待 semaphore 或创建锁的任务可以取消。
- 独立 MCPTools 创建失败后，已连接资源被完整关闭。
- 活跃 Agent 不会被 TTL/LRU 回收。
- 配置版本变化后旧 Agent 在空闲时失效。
- `shutdown()` 能关闭全部 Agent，重复调用保持幂等。

### 集成测试

- 两个 session 同时执行不同工具，第二轮模型请求均成功。
- 同一 session 新消息能取消旧 run，并在后续重新执行。
- 一个 session 的慢工具不会阻止其他 session 在并发额度内运行。
- 达到全局并发上限时新 run 排队且不丢消息。
- MCP 服务异常、模型异常和任务取消后均无连接泄漏。

### 线上观测

建议增加以下指标：

- `session_agent_instances`
- `session_agent_active_runs`
- `session_agent_create_total`
- `session_agent_evict_total{reason}`
- `session_agent_create_duration_seconds`
- `session_agent_run_queue_size`
- `mcp_connections_by_server`
- `mcp_connect_duration_seconds`
- `model_invalid_tool_result_total`

## 10. 验收标准

- 两个或更多 session 同时调用工具，不再出现 `tool_use_id` 错配。
- 相同 session 仍严格串行，并支持新消息打断。
- 不同 session 的 Agent、hooks、上下文和 Agent 可变状态互相隔离。
- model、MCPTools 和 Skills 的共享边界有明确测试结论；未通过并发验证的资源不得共享。
- 达到并发上限时只排队，不丢消息、不重复创建 Agent。
- Agent 回收后，其 MCP 连接全部关闭。
- runtime config 更新后，旧实例能够安全失效。
- 进程关闭后 session Agent、清理任务和 MCP 连接全部退出。
- 内存、数据库连接和 MCP 连接保持在配置上限内。

## 11. 推荐决策

推荐首先采用 Agno fresh Agent/Factory 思路隔离 Agent 可变状态，同时共享 DB。model、MCPTools 和 Skills 不预设必须共享或必须独立，而应由并发、取消、异常恢复和资源容量测试决定。

如果共享重资源通过测试，优先共享以降低连接数、内存和冷启动成本；如果发现状态竞争或取消传播问题，再对对应资源实施 session 独立，而不是一次性复制所有重资源。

灰度阶段保留当前全局 Agent run lock 作为紧急回退开关，并通过低并发配置逐步验证资源容量。完成隔离和线上验证后，再移除全局锁。
