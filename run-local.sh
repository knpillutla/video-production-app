#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
docker info >/dev/null
if [ ! -f .env ]; then
  command -v openssl >/dev/null || { echo 'Install openssl or copy .env.example to .env and replace secrets.'; exit 1; }
  umask 077
  printf 'POSTGRES_PASSWORD=%s\nMUSICSTUDIO_API_TOKEN=%s\nMUSICSTUDIO_MEDIA_PATH=./media\nMUSICSTUDIO_STORAGE_BACKEND=local\nMUSICSTUDIO_SESSION_SECRET=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .env
fi
[ -f providers.local.json ] || cp providers.example.json providers.local.json
mkdir -p media
# Linux bind mount must be writable by container UID 10001; do not chmod a shared media library.
if [ "$(uname -s)" = Linux ] && [ ! -w media ]; then echo 'Grant your user and container UID 10001 access to media.'; exit 1; fi
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 240
echo 'Studio: http://localhost:3000 | API: http://localhost:8000/docs'


