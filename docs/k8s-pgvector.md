# Agno Pgvector K8s 部署说明

本文档说明如何把 `agno-agent` 依赖的 pgvector/Postgres 数据库部署到 Kubernetes。

清单文件：

```text
teamchat/deploy/k8s/12-pgvector.yaml
```

该清单包含：

- `Secret/agno-pgvector`
- `Service/agno-pgvector`
- `StatefulSet/agno-pgvector`
- `volumeClaimTemplates` 创建的数据库 PVC

所有资源默认部署到：

```text
sabio-agents
```

数据库 PVC 默认使用集群中的 StorageClass：

```text
longhorn
```

## 1. 部署

先确保 namespace 存在：

```bash
kubectl create namespace sabio-agents --dry-run=client -o yaml | kubectl apply -f -
```

部署 pgvector：

```bash
kubectl apply -f /home/yangxu/gitspace/ai/sabio/teamchat/deploy/k8s/12-pgvector.yaml
```

## 2. 验证状态

查看 Pod、Service、PVC：

```bash
kubectl -n sabio-agents get pod,svc,pvc -l app.kubernetes.io/name=agno-pgvector
```

如果 Pod 一直是 `Pending`，优先查看 PVC：

```bash
kubectl -n sabio-agents describe pvc pgdata-agno-pgvector-0
```

PVC 应绑定到 `longhorn` 提供的 PV。

查看日志：

```bash
kubectl -n sabio-agents logs statefulset/agno-pgvector -c postgres
```

验证数据库连接：

```bash
kubectl -n sabio-agents exec -it statefulset/agno-pgvector -c postgres -- \
  psql -U ai -d ai -c 'select version();'
```

## 3. 配置 agno-agent 环境变量

因为数据库和 agent runtime 都在 `sabio-agents` namespace 下，`AGNO_DB_HOST` 可以使用短 Service 名：

```text
AGNO_DB_HOST=agno-pgvector
AGNO_DB_PORT=5432
AGNO_DB_USER=ai
AGNO_DB_PASSWORD=ai
```

如果需要跨 namespace 访问，也可以使用完整 DNS：

```text
AGNO_DB_HOST=agno-pgvector.sabio-agents.svc.cluster.local
```

在 Sabio 管理后台的 `agent.runtime.env` 中配置上述变量。`AGNO_DB_PASSWORD` 应标记为 secret。

`agno-agent` 会把数据库名自动设为当前 `AGNO_TEAMCHAT_AGENT_ID`，并在启动时自动创建对应数据库。

## 4. 更新配置

修改 `teamchat/deploy/k8s/12-pgvector.yaml` 后重新 apply：

```bash
kubectl apply -f /home/yangxu/gitspace/ai/sabio/teamchat/deploy/k8s/12-pgvector.yaml
```

如果修改了 `Secret` 中的账号密码，已有 Postgres 数据目录不会自动重置密码。生产环境应优先通过 SQL 修改用户密码，或在确认不保留数据时删除 PVC 后重新部署。

## 5. 删除

删除 K8s 资源：

```bash
kubectl delete -f /home/yangxu/gitspace/ai/sabio/teamchat/deploy/k8s/12-pgvector.yaml
```

删除 StatefulSet 不一定删除 PVC。确认数据库数据不再需要后，再删除 PVC：

```bash
kubectl -n sabio-agents delete pvc -l app.kubernetes.io/name=agno-pgvector
```
