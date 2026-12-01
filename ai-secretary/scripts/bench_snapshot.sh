#!/usr/bin/env bash
# Packs what the benchmark needs into one file: conversations, the task and report stores,
# kept voice recordings and the glossary. Leaves out .env, the Google key and Hermes' login file.
#
# Run on the VM:  bash scripts/bench_snapshot.sh            (file name: bench-<date>-<time>.tgz)
# The file is written to ~/bench-snapshots. It holds the client's real messages: keep it private.
set -euo pipefail
cd "$(dirname "$0")/.."
name="${1:-bench-$(date +%F-%H%M).tgz}"
mkdir -p "$HOME/bench-snapshots"
tar czf "$HOME/bench-snapshots/$name" --ignore-failed-read \
    data/hermes/state.db data/hermes/state.db-wal data/hermes/state.db-shm data/hermes/cache/audio \
    data/local/data data/local/audio data/local/glossary.yaml 2>/dev/null || true
ls -lh "$HOME/bench-snapshots/$name"
