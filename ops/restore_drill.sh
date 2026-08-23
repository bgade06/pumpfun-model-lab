#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "usage: $0 BACKUP_FILE" >&2
  exit 2
fi

backup_file=$1
drill_database=pumpfun_restore_drill

if [ ! -f "$backup_file" ]; then
  echo "backup not found: $backup_file" >&2
  exit 2
fi

cleanup() {
  docker compose exec -T postgres dropdb \
    --username pumpfun --if-exists "$drill_database" >/dev/null
}
trap cleanup EXIT INT TERM

cleanup
docker compose exec -T postgres createdb --username pumpfun "$drill_database"
docker compose exec -T postgres pg_restore \
  --username pumpfun \
  --dbname "$drill_database" \
  --exit-on-error \
  --no-owner <"$backup_file"
docker compose exec -T postgres psql \
  --username pumpfun \
  --dbname "$drill_database" \
  --set ON_ERROR_STOP=1 \
  --command "SELECT version_num FROM alembic_version; SELECT count(*) FROM token_events;"
echo "restore drill passed: $backup_file"
