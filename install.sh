#!/bin/sh
# Bootstrap a released bundle or checkout without requiring system Python.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -f "$here/install.py" ]; then
    installer="$here/install.py"
else
    installer="$here/src/tide/app/installation.py"
fi
if [ ! -f "$installer" ]; then
    echo 'Use install.sh from the extracted Tide release or complete checkout.' >&2
    exit 1
fi
# Keep installer state inside Tide, not in a possibly inaccessible shared uv cache.
installation_root() {
    selected="${TIDE_INSTALL_ROOT:-$HOME/.local/share/tide-install}"
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --root) shift; [ "$#" -gt 0 ] || { echo '--root requires a path' >&2; return 1; }; selected="$1" ;;
            --root=*) selected="${1#--root=}" ;;
        esac
        shift
    done
    case "$selected" in '~') selected="$HOME" ;; '~/'*) selected="$HOME/${selected#\~/}" ;; esac
    printf '%s\n' "$selected"
}
tide_root=$(installation_root "$@")
export UV_CACHE_DIR="$tide_root/cache/uv"
export UV_PYTHON_INSTALL_DIR="$tide_root/python"
export PYTHONUTF8=1
if command -v uv >/dev/null 2>&1; then
    uv_command=$(command -v uv)
else
    uv_dir="$tide_root/tools"
    if [ ! -x "$uv_dir/uv" ]; then
        mkdir -p "$uv_dir"
        download=$(mktemp "${TMPDIR:-/tmp}/tide-uv.XXXXXX")
        trap 'rm -f "$download"' EXIT HUP INT TERM
        if command -v curl >/dev/null 2>&1; then
            curl -fLsS https://astral.sh/uv/install.sh -o "$download"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "$download" https://astral.sh/uv/install.sh
        else
            echo 'Tide install requires curl or wget when uv is not already installed.' >&2
            exit 1
        fi
        UV_INSTALL_DIR="$uv_dir" UV_NO_MODIFY_PATH=1 sh "$download"
        rm -f "$download"
        trap - EXIT HUP INT TERM
    fi
    uv_command="$uv_dir/uv"
fi
export TIDE_UV="$uv_command"
exec "$uv_command" run --no-project --python 3.12 "$installer" --bundle "$here" "$@"
