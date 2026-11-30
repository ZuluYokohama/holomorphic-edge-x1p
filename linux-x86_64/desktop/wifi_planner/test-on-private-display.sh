#!/bin/sh
# Use Ubuntu's cookie-protected xvfb-run with an installed or temporarily staged Xvfb.
set -eu
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
if [ -n "${WIFI_XVFB_DIR:-}" ]; then
    PATH="$WIFI_XVFB_DIR/usr/bin:$PATH"
fi
if ! command -v xvfb-run >/dev/null || ! command -v Xvfb >/dev/null; then
    (cd "$tmp" && apt-get download xvfb && dpkg-deb -x ./xvfb_*.deb extracted)
    PATH="$tmp/extracted/usr/bin:$PATH"
fi
export PATH
if [ "$#" -eq 0 ]; then
    set -- /usr/bin/python3 -B "$base/test_gui.py"
fi
exec_status=0
XDG_DATA_HOME="$tmp/data" XDG_CONFIG_HOME="$tmp/config" XDG_CACHE_HOME="$tmp/cache" \
GSETTINGS_BACKEND=memory GDK_DEBUG=no-portals WIFI_PLANNER_PRIVATE_DISPLAY=1 GDK_BACKEND=x11 GSK_RENDERER=cairo xvfb-run -a -s '-screen 0 1250x940x24 -nolisten tcp' "$@" || exec_status=$?
exit "$exec_status"
