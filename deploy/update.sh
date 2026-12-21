#!/usr/bin/env bash
# Update Preread to the latest origin/main: back up, pull, restart, check; on failure go back.
#
#   from your computer:  git push && ssh preread sudo bash /opt/preread/deploy/update.sh
#
# Runs install.sh when requirements.txt or deploy/ changed, otherwise only restarts the app.
# If the new version does not answer, the code goes back to the previous commit, and when the
# DB schema version changed, the vocab DBs come back from the backup taken just before.
# The site is down for a few seconds; an AI call in progress is cut off.
set -euo pipefail

CODE=/opt/preread
HOME_DIR=/var/lib/preread
BACKUPS=/var/backups/preread
PY=$CODE/.venv/bin/python

# Every vocab DB's schema version, e.g. "2 2".
schema() {
  local db
  for db in "$HOME_DIR"/data/vocab.db "$HOME_DIR"/users/*/data/vocab.db; do
    [ -f "$db" ] || continue
    sudo -u preread "$PY" -c 'import sqlite3, sys
print(sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True).execute("PRAGMA user_version").fetchone()[0])' "$db"
  done | tr '\n' ' '
}

answers() {
  for _ in $(seq 60); do
    curl -fs -o /dev/null http://127.0.0.1:8765/login && return 0
    sleep 1
  done
  return 1
}

# Restart, through install.sh when $1 is "install".
start() {
  if [ "$1" = install ]; then
    bash "$CODE/deploy/install.sh" || return 1
  else
    systemctl restart preread
  fi
  answers
}

restore_dbs() {
  local members
  systemctl stop preread
  members=$(tar -tzf "$1" | grep -E '^(users/[^/]+/)?data/vocab\.db$')
  for m in $members; do rm -f "$HOME_DIR/$m-wal" "$HOME_DIR/$m-shm"; done
  # shellcheck disable=SC2086
  tar -xzf "$1" -C "$HOME_DIR" $members
  chown -R preread:preread "$HOME_DIR"
}

main() {
  [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
  exec 9>/run/preread-update.lock
  flock -n 9 || { echo "another update is running"; exit 1; }
  cd "$CODE"

  git fetch -q origin main
  old=$(git rev-parse HEAD)
  new=$(git rev-parse origin/main)
  if [ "$old" = "$new" ]; then
    echo "already up to date: $(git log -1 --format='%h %s')"; exit 0
  fi
  git merge-base --is-ancestor "$old" "$new" || { echo "ERROR: origin/main does not follow $old; not touching it"; exit 1; }

  echo "backing up..."
  since=$(date +%s)
  systemctl start preread-backup.service
  archive=$(ls -1t "$BACKUPS"/preread-*.tar.gz | head -1)
  [ "$(stat -c %Y "$archive")" -ge "$since" ] || { echo "ERROR: no new backup"; exit 1; }
  echo "backup: $archive"
  schema_before=$(schema)

  git merge -q --ff-only "$new"
  git log --format='  %h %s' "$old..$new"
  how=restart
  if git diff --name-only "$old" "$new" | grep -qE '^(requirements\.txt|deploy/)'; then how=install; fi
  echo "updating ($how)..."
  if start "$how"; then
    echo "ok: $(git log -1 --format='%h %s')  schema: $(schema)"; exit 0
  fi

  echo "ERROR: the new version does not answer; last log lines:"
  journalctl -u preread -n 30 --no-pager || true
  echo "going back to $(git log -1 --format='%h %s' "$old")"
  git reset -q --hard "$old"
  if [ "$(schema)" != "$schema_before" ]; then
    echo "schema changed ($schema_before-> $(schema)); restoring the vocab DBs from $archive"
    restore_dbs "$archive"
  fi
  if start "$how"; then
    echo "rolled back; the site runs the old version"
  else
    echo "ERROR: the old version does not answer either; see: journalctl -u preread -n 50"
  fi
  exit 1
}

# All of the script is read before main runs, so the pull cannot change it mid-run.
main "$@"; exit
