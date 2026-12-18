#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[voice-hotkey] Installing dependencies..."
sudo apt-get install -y xbindkeys xterm xdotool

echo "[voice-hotkey] Installing /usr/local/bin/voice-hotkey..."
sudo install -m 0755 "$SCRIPT_DIR/voice-hotkey" /usr/local/bin/voice-hotkey

echo "[voice-hotkey] Writing ~/.xbindkeysrc..."
if [[ -f ~/.xbindkeysrc ]]; then
    if grep -Fq -- "voice-hotkey" ~/.xbindkeysrc; then
        echo "  Already present in ~/.xbindkeysrc — skipping."
    else
        {
            echo ""
            cat "$SCRIPT_DIR/.xbindkeysrc.example"
        } >> ~/.xbindkeysrc
        echo "  Appended to existing ~/.xbindkeysrc."
    fi
else
    cp "$SCRIPT_DIR/.xbindkeysrc.example" ~/.xbindkeysrc
    echo "  Created ~/.xbindkeysrc."
fi

echo "[voice-hotkey] Starting xbindkeys daemon..."
pkill -u "$USER" -x xbindkeys 2>/dev/null || true
sleep 0.2
if [[ -n "${DISPLAY:-}" ]]; then
    xbindkeys
    PIDS="$(pgrep -u "$USER" -x xbindkeys | paste -sd, - || true)"
    if [[ -n "$PIDS" ]]; then
        echo "  xbindkeys running (PID $PIDS)."
    else
        echo "  Warning: xbindkeys did not stay running (check ~/.xbindkeysrc)." >&2
    fi
else
    echo "  Skipping live xbindkeys start (DISPLAY is unset; will start on next desktop login)."
fi

# Detect shell RC file
SHELL_RC=""
if [[ -f ~/.zshrc ]]; then
    SHELL_RC=~/.zshrc
elif [[ -f ~/.bashrc ]]; then
    SHELL_RC=~/.bashrc
fi

if [[ -n "$SHELL_RC" ]]; then
    if grep -Fq -- "xbindkeys" "$SHELL_RC"; then
        echo "[voice-hotkey] Autostart already in $SHELL_RC — skipping."
    else
        {
            echo ""
            echo "# voice-hotkey push-to-talk daemon"
            # shellcheck disable=SC2016
            echo 'pgrep -u "$USER" -x xbindkeys >/dev/null || xbindkeys'
        } >> "$SHELL_RC"
        echo "[voice-hotkey] Autostart added to $SHELL_RC."
    fi
fi

echo ""
echo "Done! Press Ctrl+Alt+V to start push-to-talk."
echo "Make sure voice-input is installed: https://github.com/danindiana/voice-input"
