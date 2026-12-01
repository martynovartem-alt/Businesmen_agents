#!/usr/bin/env bash
# One command on the Mac: take a snapshot on the VM, copy it here, unpack it and update the table of cases.
#
#   bash ai-secretary/bench/collect.sh
#
# Settings (all optional), read from <bench folder>/ids.env if that file exists:
#   OWNER_ID, OPERATOR_ID   Telegram IDs, so rows say "владелец" / "оператор" instead of a number
#   VM                      Multipass VM name (default: secretary)
# The bench folder is ../../benchmark next to the project, or $BENCH if you set it. It holds the
# client's real messages and must stay outside the folder you publish.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
BENCH="${BENCH:-$here/../../benchmark}"
mkdir -p "$BENCH/raw/archive"
[ -f "$BENCH/ids.env" ] && . "$BENCH/ids.env"
VM="${VM:-secretary}"
name="bench-$(date +%F-%H%M).tgz"

echo "1/4 snapshot on the VM"
multipass exec "$VM" -- bash /home/ubuntu/Businesmen_agents/ai-secretary/scripts/bench_snapshot.sh "$name"
echo "2/4 copy to the Mac"
multipass transfer "$VM:/home/ubuntu/bench-snapshots/$name" "$BENCH/raw/archive/"
echo "3/4 unpack"
tar xzf "$BENCH/raw/archive/$name" -C "$BENCH/raw"
echo "4/4 update the table"
python3 "$here/extract_cases.py" --snapshot "$BENCH/raw/data" --out "$BENCH/cases.xlsx" \
    --owner "${OWNER_ID:-}" --operator "${OPERATOR_ID:-}"
echo "done: $BENCH/cases.xlsx"
