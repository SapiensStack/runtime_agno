# Agno Agent 部署

由 Sabio 管理后台配置镜像和环境变量，统一管理 Agent 生命周期。数据库复用 Teamchat 部署的 [PostgreSQL 服务](k8s-pgvector.md)。

## Q:能通过container id来停止或者启动吗？

可以，直接用 `docker` 命令：

```bash
# 停止
docker stop <container_id>

# 启动（已存在的容器）
docker start <container_id>

# 查看所有容器（含已停止的）
docker ps -a

# 移除指定容器
docker rm <容器名或ID>

# 强制移除运行中的容器
docker rm -f <容器名或ID>
```

container_id 不用写全，前几位能唯一区分就行，比如 `docker stop a3f`。🐾

## Q:如何进入正在运行中的docker容器命令行？

标准命令：

```bash
docker exec -it <容器名或ID> bash
```

如果容器里没有 bash，用 sh：

```bash
docker exec -it <容器名或ID> sh
```

---

**先查容器名：**

```bash
docker ps
```

找到对应容器的 `NAMES` 或 `CONTAINER ID` 列，然后替换进去。

---

**agno-playground 的容器，直接运行：**进 agentos 容器：

```bash
docker exec -it agno-playground-agentos-1 bash
```

进 db（Postgres）容器：

```bash
docker exec -it agno-playground-db-1 bash
```
