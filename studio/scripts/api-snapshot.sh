#!/usr/bin/env sh
# Refreshes Studio's snapshot of the Core OpenAPI document (src/api/openapi.json).
#
# Uses core/openapi.json when Core exports it (Backend WP-B8); until then it
# builds the document from Core's application factory, which needs uv. The
# database URL is a placeholder: building the document opens no connection.
# Run `npm run api:types` afterwards.
set -eu

studio_dir=$(cd "$(dirname "$0")/.." && pwd)
core_dir="$studio_dir/../core"
target="$studio_dir/src/api/openapi.json"

if [ -f "$core_dir/openapi.json" ]; then
  cp "$core_dir/openapi.json" "$target"
else
  (
    cd "$core_dir"
    FRAMEHALL_DATABASE_URL="postgresql+asyncpg://openapi-export@127.0.0.1:1/unused" \
      FRAMEHALL_LOG_LEVEL=WARNING uv run --quiet python -c \
      'import json, sys; from framehall.app import create_app; json.dump(create_app().openapi(), sys.stdout, indent=2, sort_keys=True); print()'
  ) > "$target.tmp"
  mv "$target.tmp" "$target"
fi
echo "Wrote $target"
