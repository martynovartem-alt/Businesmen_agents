#!/usr/bin/env bash
# Local speech-to-text for Hermes (stt.provider: local_command).
#
# Hermes calls:  transcribe.sh {input_path} {output_dir}   (shlex-split, no shell, 300 s timeout)
# and reads the first .txt file in {output_dir}; a non-zero exit is reported as an STT failure.
#
# Pipeline: any audio -> 16 kHz mono wav (ffmpeg) -> GigaAM-v3 via transcribe.cpp
#           -> glossary correction -> transcript.txt
# No audio leaves the host. A copy of the audio is kept for AUDIO_KEEP_DAYS, then deleted
# (0 = keep no copy). Only files this script wrote are ever deleted: the clean-up matches
# its own name pattern in AUDIO_DIR itself, so a wrong AUDIO_DIR cannot eat other files.
#
# Configure in .env:
#   STT_BINARY      path to the transcribe.cpp CLI          (default: /opt/stt/transcribe-cli)
#   STT_MODEL       path to the GigaAM-v3 GGUF file         (default: /opt/stt/gigaam-v3-e2e-rnnt-Q8_0.gguf)
#   STT_ARGS        CLI args; {model} {wav} {out} are filled in (default below)
# transcribe-cli prints headers and a token dump on stdout, so the plain
# transcript is taken from the file written by `-o {out}`; stdout is discarded.
# Checked with transcribe.cpp (handy-computer) + gigaam-v3-e2e-rnnt-Q8_0 on 2026-11-21.
set -euo pipefail
umask 077   # transcripts and audio copies are readable by the assistant's user only

in="$1"; out_dir="$2"
# Hermes runs this without a shell and with a scrubbed environment (secrets removed,
# other variables kept). Fall back to the container's standard config path anyway,
# so the glossary step can never silently look in the wrong place.
export SECRETARY_CONFIG="${SECRETARY_CONFIG:-/data/local/client.yaml}"
STT_BINARY="${STT_BINARY:-/opt/stt/transcribe-cli}"
STT_MODEL="${STT_MODEL:-/opt/stt/gigaam-v3-e2e-rnnt-Q8_0.gguf}"
# (kept in a separate variable: braces inside ${VAR:-default} would end the expansion early)
DEFAULT_STT_ARGS='-m {model} --language ru --timestamps none -q -o {out} {wav}'
STT_ARGS="${STT_ARGS:-$DEFAULT_STT_ARGS}"
AUDIO_DIR="${AUDIO_DIR:-${HERMES_HOME:-$HOME/.hermes}/local/audio}"
AUDIO_KEEP_DAYS="${AUDIO_KEEP_DAYS:-7}"

mkdir -p "$out_dir" "$AUDIO_DIR"
wav="$(mktemp --suffix=.wav)"
trap 'rm -f "$wav"' EXIT

ffmpeg -nostdin -loglevel error -y -i "$in" -ar 16000 -ac 1 "$wav"

args="${STT_ARGS//\{model\}/$STT_MODEL}"
args="${args//\{wav\}/$wav}"
args="${args//\{out\}/$out_dir/transcript.txt}"
set -f   # the argument string is split on spaces only; never glob-expanded
# shellcheck disable=SC2086
"$STT_BINARY" $args > /dev/null 2> "$out_dir/stt.log" || { cat "$out_dir/stt.log" >&2; exit 1; }
set +f
rm -f "$out_dir/stt.log"   # Hermes reads the first .txt in out_dir; keep only the transcript
if [ ! -s "$out_dir/transcript.txt" ]; then echo "empty transcript" >&2; exit 1; fi

secretary-glossary-fix "$out_dir/transcript.txt" || true

# keep a copy of the audio for debugging, then expire old copies
case "$AUDIO_KEEP_DAYS" in ''|*[!0-9]*) AUDIO_KEEP_DAYS=7 ;; esac
if [ "$AUDIO_KEEP_DAYS" -gt 0 ]; then
  cp "$in" "$AUDIO_DIR/$(date +%Y%m%d-%H%M%S)-$(basename "$in")" 2>/dev/null || true
fi
find "$AUDIO_DIR" -maxdepth 1 -type f -name '20[0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]-*' \
     -mtime "+$AUDIO_KEEP_DAYS" -delete 2>/dev/null || true
