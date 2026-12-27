#!/bin/bash
# 构建 agno-agent Docker 镜像
# 用法：bash scripts/build.sh [--no-cache]
set -e

cd "$(dirname "$0")/.."

# 从 pyproject.toml 读取镜像名和版本号
IMAGE_NAME=$(python3 -c "import tomllib; d=tomllib.load(open('pyproject.toml','rb')); print(d['project']['name'])")
IMAGE_TAG=$(python3 -c "import tomllib; d=tomllib.load(open('pyproject.toml','rb')); print(d['project']['version'])")
BASE_IMAGE="${BASE_IMAGE:-python:3.12-slim-bookworm}"

NO_CACHE=""
if [[ "$1" == "--no-cache" ]]; then
  NO_CACHE="--no-cache"
  echo "🔄 强制重新构建（--no-cache）"
fi

echo "🐳 构建镜像：${IMAGE_NAME}:${IMAGE_TAG}"
echo "📦 基础镜像：${BASE_IMAGE}"
docker build $NO_CACHE \
  --build-arg "BASE_IMAGE=${BASE_IMAGE}" \
  -t "${IMAGE_NAME}:${IMAGE_TAG}" .

echo "✅ 构建完成：${IMAGE_NAME}:${IMAGE_TAG}"
