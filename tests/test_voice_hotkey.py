"""Automated regression & security tests for voice-hotkey."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "voice-hotkey"


def _make_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _setup_mock_bin(
    bin_dir: Path,
    *,
    voice_output: str = "hello world",
    voice_rc: int = 0,
    voice_sleep: float = 0.0,
    window_id: str = "12345678",
) -> Path:
    log_file = bin_dir / "xdotool.log"

    _make_exec(
        bin_dir / "xdotool",
        f"""#!/usr/bin/env bash
if [[ "$1" == "getactivewindow" ]]; then
    printf '%s\\n' {window_id!r}
    exit 0
fi
printf '%s\\n' "$*" >> {str(log_file)!r}
exit 0
""",
    )

    # Mock xterm: find `-e` and exec the remaining argv directly (matching real xterm).
    _make_exec(
        bin_dir / "xterm",
        """#!/usr/bin/env bash
while [[ $# -gt 0 ]]; do
    if [[ "$1" == "-e" ]]; then
        shift
        exec "$@"
    fi
    shift
done
exit 1
""",
    )

    sleep_cmd = f"sleep {voice_sleep}" if voice_sleep > 0 else ""
    out_file = bin_dir / "voice-output.bin"
    out_file.write_bytes(voice_output.encode("utf-8"))
    _make_exec(
        bin_dir / "voice-input",
        f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {str(bin_dir / 'voice-input.args')!r}
{sleep_cmd}
cat -- {str(out_file)!r}
exit {voice_rc}
""",
    )

    return log_file


def _env_with(bin_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
    env["XDG_RUNTIME_DIR"] = str(bin_dir)
    if extra:
        env.update(extra)
    return env


def test_help_and_invalid_args() -> None:
    res = subprocess.run([str(SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    assert "USAGE" in res.stdout

    for bad in [
        ["--bogus"],
        ["--model"],
        ["--model", ""],
        ["--model="],
        ["--model", "../etc/passwd"],
        ["--model", "-rf"],
        ["--lang"],
        ["--lang="],
        ["--lang", "EN"],
        ["--lang", "en;id"],
        ["--lang", "english"],
        ["--silence-ms"],
        ["--silence-ms="],
        ["--silence-ms", "50"],
        ["--silence-ms", "99999"],
        ["--silence-ms", "0300"],
        ["--silence-ms", "abc"],
    ]:
        r = subprocess.run([str(SCRIPT), *bad], capture_output=True, text=True, check=False)
        assert r.returncode != 0, f"voice-hotkey must reject {bad}"


def test_sanitizes_newlines_and_prevents_tmpdir_command_injection(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Hostile TMPDIR with spaces, single quote, and shell command substitution
    pwn_marker = tmp_path / "pwned"
    tricky_tmp = tmp_path / "tmp 'dir' $(touch pwned);"
    tricky_tmp.mkdir()

    log_file = _setup_mock_bin(
        bin_dir,
        voice_output="\x1b[31mhello\nrm -rf /\r\x07\t\u202e\u009b$(echo pwn)\n",
    )

    res = subprocess.run(
        [str(SCRIPT), "--model", "medium"],
        cwd=tmp_path,
        env=_env_with(bin_dir, {"TMPDIR": str(tricky_tmp)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert not pwn_marker.exists(), "TMPDIR command injection occurred!"

    # Temp files must be cleaned up
    assert list(tricky_tmp.iterdir()) == []

    # Model argument forwarded cleanly
    assert (bin_dir / "voice-input.args").read_text(encoding="utf-8").strip() == "--mode print --model medium"

    # xdotool refocused window, typed single-line sanitized text, and did NOT press Return
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "windowfocus --sync 12345678"
    assert lines[1] == "type --clearmodifiers --delay 20 -- hello rm -rf /  $(echo pwn)"
    assert len(lines) == 2, "must not auto-submit without --submit"


def test_submit_flag_presses_return(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = _setup_mock_bin(bin_dir, voice_output="ship it")

    res = subprocess.run(
        [str(SCRIPT), "--submit"],
        env=_env_with(bin_dir, {"TMPDIR": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "windowfocus --sync 12345678",
        "type --clearmodifiers --delay 20 -- ship it",
        "key Return",
    ]


def test_nonzero_voice_input_does_not_type(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = _setup_mock_bin(bin_dir, voice_output="partial output", voice_rc=1)

    res = subprocess.run(
        [str(SCRIPT)],
        env=_env_with(bin_dir, {"TMPDIR": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    assert not log_file.exists(), "failed voice-input must never type partial output"


def test_concurrent_invocation_skipped_via_flock(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_mock_bin(bin_dir, voice_output="first", voice_sleep=0.8)
    env = _env_with(bin_dir, {"TMPDIR": str(tmp_path)})

    p1 = subprocess.Popen([str(SCRIPT)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.15)
    p2 = subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    p1.wait(timeout=10)

    assert p1.returncode == 0
    assert p2.returncode == 0
    assert "Already recording" in p2.stderr


def test_lang_auto_stop_and_silence_ms_forwarded(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = _setup_mock_bin(bin_dir, voice_output="hola mundo")

    res = subprocess.run(
        [
            str(SCRIPT),
            "--model=small",
            "--lang",
            "auto",
            "--auto-stop",
            "--silence-ms=1200",
        ],
        env=_env_with(bin_dir, {"TMPDIR": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (
        (bin_dir / "voice-input.args").read_text(encoding="utf-8").strip()
        == "--mode print --model small --lang auto --auto-stop --silence-ms 1200"
    )
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "windowfocus --sync 12345678",
        "type --clearmodifiers --delay 20 -- hola mundo",
    ]


def test_no_auto_stop_flag_forwarded(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_mock_bin(bin_dir, voice_output="manual mode")

    res = subprocess.run(
        [str(SCRIPT), "--no-auto-stop"],
        env=_env_with(bin_dir, {"TMPDIR": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (
        (bin_dir / "voice-input.args").read_text(encoding="utf-8").strip()
        == "--mode print --no-auto-stop"
    )
