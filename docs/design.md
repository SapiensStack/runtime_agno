# 基于agno的agent设计方案

## 构造思路

1. 参考TS版本SDK，封装一个python版本的teamchat client sdk。要一模一样，完全一致。发布到python仓库
2. 基于agno简版，搭建agent实例，引用sdk，实现与teamchat的连接集成
   1. env环境变量：TEAMCHAT_SERVER_URL、TEAMCHAT_AGENT_ID、TEAMCHAT_TOKEN、ANTHROPIC_API_KEY、MODEL、DATABASE_URL（可选）。生产环境k8s集群需要考虑通过外部注入这些环境变量
   2. 生产环境，数据库方案考虑部署一个本地自己的sqlite数据库，而不是所有的agent容器共享一个数据库实例，但是一个agent容器内部是要共享一个数据库实例的
   3. 启动时从teamchat接口获取role（agent人设SOUL.md + IDENTITY.md）、instructions（AGENTS.md 红线纪律 + 开发规范）、additional_context（MEMORY.md + USER.md + AGENTS.md 部门架构）
   4. 注意容器级db单例初始化逻辑
   5. 注意，同一个Agent Id，只全局创建一次实例
   6. 开启learning能力，user_memory mode=LearningMode.ALWAYS，其余AGENTIC；add_learnings_to_context、add_history_to_context都为true
   7. 使用post_hooks注入回复teamchat消息逻辑
   8. 按照session级别隔离消息队列，每个session按序处理收到的消息
   9. 回复消息过程中，要注意定时发送typing状态
   10. 按照私聊或者群聊构建sessionId，私聊以用户id隔离，群聊以群组id隔离
       1. 每次run的时候传递的session user id，要保证同一个session id是相同的，私聊使用发送者user id，群聊使用群组id
   11. 参考OpenClaw plugin拼接sender_tag，存入session
   12. **群聊场景下禁用user_memory 和 user_profile 的提炼**，改用自定义的GroupPerUserStore来提炼
   13. **构建常驻运行的异步run循环**，保持监听teamchat消息逻辑，注意：群聊提及机制（可以看到群的所有消息，但只回复被提及的消息（这里考虑除了硬拦截提及之外，引入LLM来分析这句话是不是该回复））
3. 生成一份Agent构造函数、arun函数的参数说明文档，注意agent_id与user_id的区别
4. agent的tools按需配置，生成一份完整的内置工具说明文档

## 工具规划

1. 需要考虑动态下发tools、skills

### Toolkit 加载失败问题记录（2026-05-30）

当前启动时从 TeamChat 动态拉取 toolkit 配置，有 5 个 agno 内置 Toolkit 因**服务端配置与实际 Toolkit API 不匹配**而加载失败：

| Toolkit | 失败原因 | 服务端配置问题 |
|---|---|---|
| WebsiteTools | `add_website_to_knowledge` not present | functions 声明了 `add_website_to_knowledge`，但服务端未配置 `knowledge` 参数。该函数只在 `self.knowledge is not None` 时注册 |
| FileTools | `check_escape` not present | functions 声明了 `check_escape`，但它是内部安全校验方法，**从未被注册到 tools 列表** |
| SchedulerTools | `missing 1 required positional argument: 'db'` | 构造函数 `db` 是 required arg，服务端未传 |
| MultiMCPTools | `server_params_list or commands or urls must be provided` | 服务端未传任何连接参数 |
| SQLTools | `Could not build the database connection` | 服务端未传 `db_url` / `db_engine` / `user+password+host+port+dialect` |

#### 修复方案一：服务端修正配置（根本解决）

服务端返回的 `functions` 和 `support` 必须与 agno Toolkit 实际 API 严格对齐：

- **WebsiteTools**：若不需要知识库，functions 改为 `["read_url"]`；若需要，在 `support` 中增加 `knowledge` 配置并由客户端传参
- **FileTools**：functions 中**删除 `check_escape`**，它不是对外 tool
- **SchedulerTools**：在 `support` 中传递 `db_url` 或由客户端从环境变量读取
- **MultiMCPTools**：在 `support` 中传递 `urls`、`commands` 或 `server_params_list`
- **SQLTools**：在 `support` 中传递 `db_url`

#### 修复方案二：客户端增强容错（兜底）

在 `startup/fetch_config.py` 的 `_load_agno_toolkit()` 中为上述 toolkit 增加参数补全和自动 fallback 逻辑：

1. **WebsiteTools**：检测到 `add_website_to_knowledge` 时自动 `knowledge=None` fallback 到 `read_url`
2. **FileTools**：自动过滤掉 `check_escape`，避免 include_tools 报错
3. **SchedulerTools**：从环境变量 `SCHEDULER_DB_URL` 读取数据库连接，构建 engine 传入
4. **SQLTools**：从环境变量 `SQL_DB_URL` 读取连接串传入
5. **MultiMCPTools**：从环境变量 `MCP_SERVER_URLS` 读取 urls 传入

> 上述环境变量名仅为示例，实际命名以生产环境约定为准。

#### 长期方案：kwargs 透传

扩展 `AgnoSupport` 数据结构，增加 `config: dict[str, Any]` 字段：

```python
@dataclass
class AgnoSupport:
    image_name: str
    image_tag: str
    agno_version: str
    module: str
    class_name: str
    config: dict[str, Any] = field(default_factory=dict)  # 新增
```

客户端实例化时直接 `**support.config` 展开，服务端通过 `config` 透传任意构造函数参数。这样无需客户端硬编码每个 Toolkit 的特殊处理，服务端可以灵活配置任何 Toolkit。

## 可观测性

1. 开发的时候可以开启debug模式，生产环境可以搭建 OpenTelemetry规范的 观测工具
2. 每次 run 都会 POST 到 os-api.agno.com，注意数据隐私（默认开启）

## 性能隐患

### session表runs无限膨胀

session表的所有 run 都堆在一个 JSON 字段里，随着对话轮数增加，这个字段会越来越大。长期运行后这个字段会很大，读写都有性能问题。这是 agno 当前架构的一个已知局限。

1. Agent构造参数store_tool_messages、store_history_messages、store_media都设置为false，降低单次存储的数据量，但要注意 store_tool_messages 关了之后，看不到工具的调用详情（如果能通过观测工具看到，那就关闭就算了）
2. 挂 post_hook 在每次 run 后裁剪runs




## TODOS

agent的名字、数据库的名称，也要做成动态下发的，在创建一个agent的时候就要一并创建好。销毁一个agent的时候，也要一并销毁
