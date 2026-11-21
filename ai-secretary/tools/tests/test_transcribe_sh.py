"""transcribe.sh passes exactly the right arguments and reads the transcript from -o."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "src" / "secretary_tools" / "stt" / "transcribe.sh"
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_default_args_and_output(tmp_path):
    audio = tmp_path / "in.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(audio)], check=True)
    argv_log = tmp_path / "argv.txt"
    cli = tmp_path / "fake-cli"
    # mimics transcribe-cli: junk on stdout, the text only in the -o file; fails if the wav is missing
    cli.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" > {argv_log}
out=""; for a; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
last=""; for a; do last="$a"; done
[ -f "$last" ] || {{ echo "could not open $last" >&2; exit 2; }}
echo "audio: junk"; echo "text: junk"
echo "отчёт из реклайнс" > "$out"
""")
    cli.chmod(0o755)
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "secretary-glossary-fix").symlink_to(shutil.which("secretary-glossary-fix") or "/bin/true")
    cfg = tmp_path / "client.yaml"
    cfg.write_text(f"glossary_path: {Path(__file__).parents[2] / 'config' / 'glossary.example.yaml'}\ndata_dir: {tmp_path / 'd'}\n")
    env = {**os.environ, "STT_BINARY": str(cli), "STT_MODEL": "/m.gguf", "AUDIO_DIR": str(tmp_path / "a"),
           "SECRETARY_CONFIG": str(cfg), "PATH": f"{shim}:{os.environ['PATH']}"}
    env.pop("STT_ARGS", None)
    out = tmp_path / "out"
    subprocess.run(["bash", str(SCRIPT), str(audio), str(out)], check=True, env=env)

    argv = argv_log.read_text().split("\n")[:-1]
    assert argv[:7] == ["-m", "/m.gguf", "--language", "ru", "--timestamps", "none", "-q"]
    assert argv[7] == "-o" and argv[8] == str(out / "transcript.txt")
    assert argv[9].endswith(".wav")           # no stray characters around the path
    assert sorted(p.name for p in out.iterdir()) == ["transcript.txt"]
    assert (out / "transcript.txt").read_text().strip() == "отчёт из YCLIENTS"

    # a copy of the audio is kept, readable by its owner only
    (copy,) = (tmp_path / "a").iterdir()
    assert copy.name.endswith("-in.wav") and copy.stat().st_mode & 0o077 == 0


def test_cleanup_only_deletes_its_own_old_copies(tmp_path):
    """Even with AUDIO_DIR pointed at a folder full of other files, only old audio copies go."""
    audio = tmp_path / "in.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(audio)], check=True)
    cli = tmp_path / "fake-cli"
    cli.write_text('#!/bin/sh\nfor a; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\necho "текст" > "$out"\n')
    cli.chmod(0o755)
    shared = tmp_path / "local"                      # AUDIO_DIR set to the data folder by mistake
    (shared / "data").mkdir(parents=True)
    old = 1_600_000_000
    keep = [shared / "client.yaml", shared / "glossary.yaml", shared / "data" / "20200101-000000-nested.ogg"]
    gone = shared / "20200101-000000-voice.ogg"
    for f in keep + [gone]:
        f.write_text("x")
        os.utime(f, (old, old))
    env = {**os.environ, "STT_BINARY": str(cli), "STT_MODEL": "/m.gguf", "AUDIO_DIR": str(shared),
           "AUDIO_KEEP_DAYS": "0", "SECRETARY_CONFIG": str(tmp_path / "none.yaml"), "HERMES_HOME": str(tmp_path / "hh")}
    env.pop("STT_ARGS", None)
    subprocess.run(["bash", str(SCRIPT), str(audio), str(tmp_path / "out")], check=True, env=env)
    assert all(f.exists() for f in keep) and not gone.exists()
    assert [p.name for p in shared.iterdir() if p.is_file() and p.name.endswith("in.wav")] == []   # 0 = keep no copy
