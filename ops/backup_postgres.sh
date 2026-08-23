#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "usage: $0 BACKUP_FILE" >&2
  exit 2
fi

backup_file=$1
mkdir -p "$(dirname "$backup_file")"
docker compose exec -T postgres pg_dump \
  --username pumpfun \
  --dbname pumpfun \
  --format custom \
  --no-owner >"$backup_file"
docker compose exec -T postgres pg_restore --list <"$backup_file" >/dev/null
echo "verified backup: $backup_file"
