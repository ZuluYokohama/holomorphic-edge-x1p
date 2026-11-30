#!/bin/sh
set -eu
umask 022
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
out=${1:-"$base/build"}
mkdir -p "$out"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 755 "$stage"
app="$stage/usr/share/home-wifi-planner"
install -d "$app" "$stage/usr/bin" "$stage/usr/share/applications" "$stage/DEBIAN"
for src in wifi_planner.py model.py network.py comparison.py style.css; do
    install -m 644 "$base/$src" "$app/$src"
done
install -m 644 "$base/org.missionlab.HomeWifiPlanner.desktop" "$stage/usr/share/applications/"
cat > "$stage/usr/bin/home-wifi-planner" <<'EOF'
#!/bin/sh
prefix=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec /usr/bin/python3 -EsB "$prefix/share/home-wifi-planner/wifi_planner.py" "$@"
EOF
chmod 755 "$stage/usr/bin/home-wifi-planner"
cat > "$stage/DEBIAN/control" <<'EOF'
Package: home-wifi-planner
Version: 0.1.4
Architecture: all
Maintainer: Mission Lab <maintainer@localhost>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0
Suggests: network-manager
Section: net
Priority: optional
Description: Local 2.4 GHz Wi-Fi channel planner
 Compare supported 20 MHz router channels against a local survey.
 Use NetworkManager, manual observations or an embedded example.
EOF
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1704067200}
dpkg-deb --root-owner-group -Zxz --build "$stage" "$out/home-wifi-planner_0.1.4_all.deb"
