#!/usr/bin/env bash
# Run by preread-backup.service: one archive with the vocab DB and the articles; keeps the last 14.
set -euo pipefail
DEST=/var/backups/preread
[ -f "$VOCAB_HOME/data/vocab.db" ] || { echo "nothing to back up yet"; exit 0; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
/opt/preread/.venv/bin/python -m app.cli backup "$tmp/data/vocab.db"
out="$DEST/preread-$(date +%Y%m%d-%H%M%S).tar.gz"
tar -czf "$out.part" -C "$tmp" data -C "$VOCAB_HOME" reading
mv "$out.part" "$out"
ls -1t "$DEST"/preread-*.tar.gz | tail -n +15 | xargs -r rm -f
echo "$out"
