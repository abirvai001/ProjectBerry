#!/usr/bin/env bash
# Project Berry — run from a source checkout
set -uo pipefail
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

GTK_PY="${CLIP_DESK_UI_PYTHON:-/usr/bin/python3}"
PROJECT_PY="${CLIP_DESK_PYTHON:-}"

if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ] && [ -d "/run/user/$(id -u)" ]; then
 export XDG_RUNTIME_DIR="/run/user/$(id -u)"
 for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
  case "$sock" in *.lock) continue ;; esac
  if [ -S "$sock" ]; then export WAYLAND_DISPLAY="$(basename "$sock")"; break; fi
 done
fi

"$GTK_PY" -c 'import gi; gi.require_version("Gtk","4.0"); from gi.repository import Gtk' 2>/dev/null \
 || { echo "GTK 4 Python bindings are missing: sudo apt install python3-gi gir1.2-gtk-4.0" >&2; exit 1; }

# A venv next to the checkout carries the analysis stack (faster-whisper, numpy, av, opencv).
if [ -z "$PROJECT_PY" ]; then
 [ -x "$APP_DIR/venv/bin/python" ] && PROJECT_PY="$APP_DIR/venv/bin/python"
fi
if [ -n "$PROJECT_PY" ] && [ ! -x "$PROJECT_PY" ]; then PROJECT_PY=""; fi

export CLIP_DESK_PYTHON="${PROJECT_PY:-$GTK_PY}"
export CLIP_DESK_HOME="$APP_DIR"
export CLIP_DESK_OUTPUT="${CLIP_DESK_OUTPUT:-$HOME/Project Berry}"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
# Guarantee the bundled Inter font without touching system font dirs.
if [ -d "$APP_DIR/assets/fonts" ]; then
  mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}/project-berry"
  FC="${XDG_CACHE_HOME:-$HOME/.cache}/project-berry/fonts.conf"
  {
    echo '<?xml version="1.0"?>'
    echo '<fontconfig>'
    echo '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
    echo "  <dir>$APP_DIR/assets/fonts</dir>"
    echo '</fontconfig>'
  } > "$FC"
  export FONTCONFIG_FILE="$FC"
fi

exec "$GTK_PY" "$APP_DIR/clip_desk.py" "$@"
