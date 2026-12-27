先看源码搞清楚 system prompt 的拼接逻辑，再查数据库里的 memory 记录：清楚了。现在再查数据库里那条 memory 记录的具体内容：原因找到了。对照源码 3.3.9 节：

```python
if agent.add_memories_to_context:   # ← 关键开关
    user_memories = agent.memory_manager.get_user_memories(user_id=user_id)
```

**memory 没有拼进 system prompt，是因为 `add_memories_to_context` 没有开启。**

看一下当前 agent 的配置：只开了 `enable_agentic_memory=True`（让 agent 有能力调用 `update_user_memory` 工具写记忆），但没有开 **`add_memories_to_context=True`**（把已有记忆读出来注入 system prompt）。

---

## 总结

**system prompt 的拼接顺序（代码里的 3.3.x）：**

1. `description`
2. `role`
3. `instructions`
4. 工具指令（markdown 格式、datetime 等）
5. `expected_output`
6. `additional_context`
7. **`add_memories_to_context`** → 从 DB 读 `agno_memories`，按 `user_id` 查，注入 `<memories_from_previous_interactions>`
8. session summary
9. knowledge 检索指令
10. session state

**数据库里那条 memory 没注入的原因：**

| 开关 | 当前值 | 作用 |
|------|--------|------|
| `enable_agentic_memory` | ✅ `True` | 给 agent 写记忆的**工具**（write） |
| `add_memories_to_context` | ❌ 未设置（默认 `None`） | 把已有记忆**读出来注入** system prompt（read） |

两个开关是独立的。写能力有了，但读注入没开——所以记忆存进去了，但每次推理时 agent 看不到它。

要修复就加一行：

```python
agent = Agent(
    ...
    enable_agentic_memory=True,
    add_memories_to_context=True,   # ← 加这行
)
```
