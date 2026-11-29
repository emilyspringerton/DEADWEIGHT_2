#!/usr/bin/env bash
# d2-policy-sync: keeps the live bots' packer on the checkpoint selected in NOCK (D2 AI Opponents -> "Set as opponent").
# Reads IDUNA's active d2 checkpoint, fetches its weights blob (BPMW, core/policy_net.h) when it changes, and swaps it in atomically
# at $OUT. dw2_bot --policy-file $OUT re-reads the file on its next match. No active checkpoint (or one without weights): the file
# is removed and the bots go back to the pool ships. Run by d2-policy-sync.timer every minute.
set -euo pipefail
BASE="${IDUNA_BASE:-https://okemily.com}/api/v1/game-checkpoints/d2"
OUT="${OUT:-/srv/games/d2/policy/active.bin}"
UA="d2-policy-sync/1"
dir=$(dirname "$OUT"); mkdir -p "$dir"
active=$(curl -fsS -m 20 -A "$UA" "$BASE/active") || { echo "d2-policy-sync: IDUNA unreachable, keeping the current policy"; exit 0; }
read -r id weights < <(printf '%s' "$active" | python3 -c 'import json,sys; d=json.load(sys.stdin) or {}; print(d.get("id",""), 1 if d.get("has_weights") else 0)')
if [ -z "$id" ] || [ "$weights" != 1 ]; then
  [ -f "$OUT" ] && { rm -f "$OUT" "$OUT.id"; echo "d2-policy-sync: no active checkpoint with weights, bots back on pool ships"; }
  exit 0
fi
[ -f "$OUT" ] && [ "$(cat "$OUT.id" 2>/dev/null)" = "$id" ] && exit 0
tmp=$(mktemp "$dir/.active.XXXXXX")
trap 'rm -f "$tmp"' EXIT
curl -fsS -m 120 -A "$UA" "$BASE/$id/weights?compress=none" -o "$tmp"
[ "$(head -c 4 "$tmp")" = "BPMW" ] || { echo "d2-policy-sync: checkpoint $id weights are not a BPMW blob, keeping the current policy"; exit 1; }
chmod 644 "$tmp"; mv -f "$tmp" "$OUT"; printf '%s\n' "$id" > "$OUT.id"
echo "d2-policy-sync: live bots now pack with checkpoint $id"
