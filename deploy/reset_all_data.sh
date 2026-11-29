#!/usr/bin/env bash
# 清空 Companion 的全部业务数据：PostgreSQL public schema + Redis + 本地媒体/检查点。
# 不删除代码、.env、系统用户、Docker 镜像。
#
# 用法（会二次确认）：
#   sudo bash deploy/reset_all_data.sh
#   sudo bash deploy/reset_all_data.sh --yes
#
# 可用环境变量覆盖：
#   PREFIX=/opt/companion
#   DB_CONTAINER=companion-postgres-1
#   DB_USER=companion
#   DB_NAME=companion
#   REDIS_CONTAINER=companion-redis-1
#   SERVICE=companion
set -Eeuo pipefail

PREFIX="${PREFIX:-/opt/companion}"
DB_CONTAINER="${DB_CONTAINER:-companion-postgres-1}"
DB_USER="${DB_USER:-companion}"
DB_NAME="${DB_NAME:-companion}"
REDIS_CONTAINER="${REDIS_CONTAINER:-companion-redis-1}"
SERVICE="${SERVICE:-companion}"

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "请用 root 运行：sudo bash $0" >&2
  exit 1
fi

if [[ "${1:-}" != "--yes" ]]; then
  cat >&2 <<'EOF'
⚠️  这会永久删除：
  - PostgreSQL 里 public schema 的全部表与数据（账号、角色、会话、消息、记忆、turn、向量、检查点）
  - Redis 全部 key
  - 本地 media / MCP state / SQLite checkpoint
不会删除：代码、.env、Docker 镜像、系统用户。

如果确认，请输入大写 RESET：
EOF
  read -r answer
  [[ "$answer" == "RESET" ]] || { echo "已取消"; exit 1; }
fi

command -v docker >/dev/null || { echo "缺少 docker" >&2; exit 1; }
docker inspect "$DB_CONTAINER" >/dev/null 2>&1 || { echo "找不到容器 $DB_CONTAINER" >&2; exit 1; }

echo "[1/5] 停止 $SERVICE"
systemctl stop "$SERVICE" 2>/dev/null || true

echo "[2/5] 清空 PostgreSQL public schema"
docker exec -i "$DB_CONTAINER" psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" <<'SQL'
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid();
DROP EXTENSION IF EXISTS vector CASCADE;
DROP SCHEMA IF EXISTS public CASCADE;
CREATE SCHEMA public;
GRANT ALL ON SCHEMA public TO CURRENT_USER;
GRANT ALL ON SCHEMA public TO public;
SQL

echo "[3/5] 重建 pgvector 扩展"
docker exec -i "$DB_CONTAINER" psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" \
  -c 'CREATE EXTENSION IF NOT EXISTS vector;'

echo "[4/5] 清空 Redis"
if docker inspect "$REDIS_CONTAINER" >/dev/null 2>&1; then
  docker exec "$REDIS_CONTAINER" redis-cli FLUSHALL
else
  echo "  未找到 $REDIS_CONTAINER，跳过（如有外部 Redis，请手动 FLUSHDB）" >&2
fi

echo "[5/5] 删除本地运行数据"
rm -rf \
  "$PREFIX/data/media" \
  "$PREFIX/data/mcp" \
  "$PREFIX/data/checkpoints.sqlite3" \
  "$PREFIX/data/checkpoints.sqlite3-shm" \
  "$PREFIX/data/checkpoints.sqlite3-wal"

if grep -q '^STORAGE_BACKEND=s3' "$PREFIX/.env" 2>/dev/null; then
  echo "⚠️  STORAGE_BACKEND=s3：对象存储里的角色卡/语音不会自动删除，需要另行清空 bucket。" >&2
fi

echo "完成。服务保持停止状态，接下来更新并重启。"
