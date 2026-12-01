#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chokricheikh
# token-doctor - https://github.com/Chokricheikh/token-doctor
#
# Run tokendoctor.py with a Python 3.8+. The interpreter is found once and cached, because the
# hooks run on every Bash and Read call and must stay fast. Without Python, hooks do nothing.
# Compatible with bash 3.2 (macOS).
src="${BASH_SOURCE[0]}"
here="${src%[/\\]*}"
[ "$here" = "$src" ] && here="."

# Fast paths in pure bash: most tool calls need nothing, so don't pay for starting Python.
case "${1:-}" in
  post-bash)
    input="$(cat)"
    # Small output is never worth squeezing (the smallest threshold is 4000 characters).
    [ "${#input}" -lt "${TOKEN_DOCTOR_MIN_INPUT:-4500}" ] && exit 0
    ;;
  guard-read)
    input="$(cat)"
    [[ "$input" =~ \"limit\"[[:space:]]*:[[:space:]]*[0-9] ]] && exit 0   # targeted reads are always fine
    if [[ "$input" =~ \"file_path\"[[:space:]]*:[[:space:]]*\"([^\"]*)\" ]]; then
      f="${BASH_REMATCH[1]//\\\\/\\}"
      name="${f##*[/\\]}"
      shopt -s nocasematch
      case "$name" in
        *.png|*.jpg|*.jpeg|*.gif|*.webp|*.bmp|*.ico|*.svg|*.pdf) exit 0 ;;   # read as media, not text
        *.lock|*lock.json|*lock.yaml|*.lockfile|go.sum|bun.lockb|*.min.js|*.min.css|*.min.mjs|*.map|*.bundle.js|*.chunk.js) ;;
        *) # only big files are left to check
           size=$({ wc -c <"$f"; } 2>/dev/null)
           [ "${size:-0}" -lt 200000 ] && exit 0 ;;
      esac
      shopt -u nocasematch
    fi
    ;;
esac

cache_dir="${CLAUDE_PLUGIN_DATA:-${TOKEN_DOCTOR_DATA:-${XDG_CACHE_HOME:-$HOME/.cache}/token-doctor}}"
cache="$cache_dir/python-path"
py=""
[ -f "$cache" ] && py="$(cat "$cache" 2>/dev/null)"
if [ -z "$py" ] || ! command -v "$py" >/dev/null 2>&1; then
  py=""
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      py="$(command -v "$cand")"
      break
    fi
  done
  [ -n "$py" ] && mkdir -p "$cache_dir" 2>/dev/null && printf '%s' "$py" >"$cache" 2>/dev/null
fi

if [ -z "$py" ]; then
  case "${1:-}" in post-bash|guard-read) exit 0 ;; esac
  echo "token-doctor needs Python 3.8 or newer." >&2
  exit 1
fi
if [ -n "${input+x}" ]; then
  exec "$py" "$here/tokendoctor.py" "$@" <<<"$input"
fi
exec "$py" "$here/tokendoctor.py" "$@"
