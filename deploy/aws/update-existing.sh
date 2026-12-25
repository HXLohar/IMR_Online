#!/usr/bin/env bash
# Run as root on the existing IMR instance after extracting the selected commit.
set -euo pipefail
SOURCE="$(cd "${1:?source directory required}" && pwd)"
REVISION="${2:?revision required}"
[[ "$REVISION" =~ ^[0-9a-f]{40}$ ]] || exit 2
[[ -f "$SOURCE/client/package-lock.json" && -f "$SOURCE/server/leaderboard.py" ]] || exit 2

# Build before interrupting the application.
if ! command -v npm >/dev/null; then dnf install -y nodejs npm; fi
cd "$SOURCE/client"
npm ci --no-audit --no-fund
npm run build

BACKUP="/var/backups/imr/releases/$REVISION"
install -d -m 700 "$BACKUP"
tar -czf "$BACKUP/previous-code.tar.gz" -C /opt/imr server client/dist
/opt/imr/.venv/bin/python - "$BACKUP/database.sqlite3" <<'PY'
import sqlite3, sys
with sqlite3.connect('/var/lib/imr/imr.sqlite3') as source, sqlite3.connect(sys.argv[1]) as target:
    source.backup(target)
PY

rollback() {
    trap - ERR
    tar -xzf "$BACKUP/previous-code.tar.gz" -C /opt/imr
    systemctl restart imr
    echo 'Deployment failed. Previous application restored; database retained.' >&2
    exit 1
}
trap rollback ERR
systemctl stop imr
for file in app.py db.py multiplayer.py leaderboard.py game/fsm.py scoring/data/fan.csv; do
    install -o imr -g imr -m 644 "$SOURCE/server/$file" "/opt/imr/server/$file"
done
# Keep older hashed chunks so tabs opened before the release can still load them.
cp -a "$SOURCE/client/dist/." /opt/imr/client/dist/
chown -R imr:imr /opt/imr/client/dist
systemctl start imr
curl -fsS --retry 15 --retry-connrefused --retry-delay 1 http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/api/leaderboard/winning-hands >/dev/null
printf '%s\n' "$REVISION" >/opt/imr/deployed-revision
trap - ERR
echo "Deployed $REVISION; backup at $BACKUP"
