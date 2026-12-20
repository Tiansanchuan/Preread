#!/usr/bin/env bash
# Run by preread-backup.service: one archive with every user's vocab DB and articles; keeps the last 14.
set -euo pipefail
DEST=/var/backups/preread
[ -f "$VOCAB_HOME/data/vocab.db" ] || { echo "nothing to back up yet"; exit 0; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
readings=()
for home in "$VOCAB_HOME" "$VOCAB_HOME"/users/*; do
  [ -f "$home/data/vocab.db" ] || continue
  rel=${home#"$VOCAB_HOME"}; rel=${rel#/}; rel=${rel:+$rel/}  # "" for the owner, "users/<name>/" for the others
  VOCAB_HOME="$home" /opt/preread/.venv/bin/python -m app.cli backup "$tmp/${rel}data/vocab.db"
  if [ -d "$home/reading" ]; then readings+=("${rel}reading"); fi
done
dbs=(data)
if [ -d "$tmp/users" ]; then dbs+=(users); fi
out="$DEST/preread-$(date +%Y%m%d-%H%M%S).tar.gz"
tar -czf "$out.part" -C "$tmp" "${dbs[@]}" -C "$VOCAB_HOME" "${readings[@]}"
mv "$out.part" "$out"
ls -1t "$DEST"/preread-*.tar.gz | tail -n +15 | xargs -r rm -f
echo "$out"
