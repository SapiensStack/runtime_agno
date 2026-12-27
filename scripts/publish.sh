#!/bin/bash
# 发布 agno-agent Docker 镜像
# 用法：
#   bash scripts/publish.sh
set -e

cd "$(dirname "$0")/.."

REGISTRY="${REGISTRY:?Set REGISTRY to the target container registry}"
NAMESPACE="${NAMESPACE:-sabio}"

IMAGE_NAME=$(python3 -c "import tomllib; d=tomllib.load(open('pyproject.toml','rb')); print(d['project']['name'])")
IMAGE_TAG=$(python3 -c "import tomllib; d=tomllib.load(open('pyproject.toml','rb')); print(d['project']['version'])")
REMOTE_IMAGE="${REGISTRY}/${NAMESPACE}/${IMAGE_NAME}:${IMAGE_TAG}"

echo "标记远端镜像：${REMOTE_IMAGE}"
docker tag "${IMAGE_NAME}:${IMAGE_TAG}" "${REMOTE_IMAGE}"

echo "推送镜像：${REMOTE_IMAGE}"
docker push "${REMOTE_IMAGE}"

echo "发布完成：${REMOTE_IMAGE}"
