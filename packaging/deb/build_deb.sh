#!/usr/bin/env bash
# Vinyl .deb csomag. Az ág identitását az app_version.py adja (APP_ID, APP_NAME, APP_VERSION),
# így a main / preview / dev csomag egymás mellett telepíthető.
# APP_ID = csomagnév, .desktop fájl és ikon neve; ez egyezik a main.py-ban a
# setDesktopFileName-nek átadottal (Wayland: ebből találja meg a KDE az ikont).
# Kimenet: packaging/deb/dist/<APP_ID>.deb
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

py_value() {
    python3 -I -c "import sys; sys.path.insert(0, '$PROJECT_DIR'); import app_version as v; print(v.$1)"
}
APP_ID="$(py_value APP_ID)"
DISPLAY_NAME="$(py_value APP_NAME)"
VERSION="$(py_value APP_VERSION)"
CHANNEL="$(py_value APP_CHANNEL)"
PACKAGE_NAME="$APP_ID"

BUILD_DIR="$SCRIPT_DIR/build"
DIST_DIR="$SCRIPT_DIR/dist"
PKG="$BUILD_DIR/package"
APP_DIR="$PKG/usr/share/$PACKAGE_NAME"

echo "Projekt könyvtár: $PROJECT_DIR/"
echo "Csomag: $PACKAGE_NAME $VERSION ($CHANNEL)"

rm -rf "$BUILD_DIR"
mkdir -p "$PKG/DEBIAN" "$APP_DIR" "$PKG/usr/bin" "$PKG/usr/share/applications" "$DIST_DIR"
rm -f "$DIST_DIR"/*.deb

# --- program ---
for f in main.py app_version.py app_paths.py app_log.py; do cp -a "$PROJECT_DIR/$f" "$APP_DIR/"; done
# tests: az Eszközök → Önellenőrzés futtatja
for d in library player ui tests; do cp -a "$PROJECT_DIR/$d" "$APP_DIR/"; done

# --- ikonok (hicolor): a program saját rajzából (ui/icons.py) ---
ICON_TMP="$(mktemp -d)"
QT_QPA_PLATFORM=offscreen python3 -I - "$PROJECT_DIR" "$ICON_TMP" <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication
app = QApplication([])
from ui.icons import app_icon
for s in (48, 64, 128, 256):
    app_icon().pixmap(s, s).save(f"{sys.argv[2]}/{s}.png")
PYEOF
for s in 48 64 128 256; do
    mkdir -p "$PKG/usr/share/icons/hicolor/${s}x${s}/apps"
    cp "$ICON_TMP/$s.png" "$PKG/usr/share/icons/hicolor/${s}x${s}/apps/$APP_ID.png"
done
rm -rf "$ICON_TMP"

# --- indító parancs ---
cat > "$PKG/usr/bin/$PACKAGE_NAME" <<EOF_BIN
#!/usr/bin/env bash
exec python3 /usr/share/$PACKAGE_NAME/main.py "\$@"
EOF_BIN

# --- menübejegyzés (Hang és videó) ---
cat > "$PKG/usr/share/applications/$APP_ID.desktop" <<EOF_DESK
[Desktop Entry]
Type=Application
Name=$DISPLAY_NAME
GenericName=Zenelejátszó
Comment=Saját fejlesztésű zenelejátszó és zenetár-kezelő
Exec=$PACKAGE_NAME
Icon=$APP_ID
Terminal=false
StartupNotify=true
StartupWMClass=$APP_ID
Categories=AudioVideo;Audio;Player;
Keywords=music;player;zene;lejátszó;mp3;flac;
EOF_DESK

# --- control + postinst/postrm ---
cat > "$PKG/DEBIAN/control" <<EOF_CTRL
Package: $PACKAGE_NAME
Version: $VERSION
Section: sound
Priority: optional
Architecture: all
Maintainer: Gergely Szabó <szabogergely26@gmail.com>
Depends: python3 (>= 3.11), python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtdbus, python3-mutagen, python3-mpv, libmpv2
Recommends: python3-numpy, libnotify-bin
Description: $DISPLAY_NAME
 Saját fejlesztésű zenelejátszó és zenetár-kezelő Linuxra.
 Előadó, album és mappa szerinti nézet, szűrés, borítók, spektrum-vizualizáció,
 tálcaikon, értesítések, vezérlés az asztal médialejátszójából (MPRIS).
 .
 A zenetár és a beállítások felhasználónként, a saját könyvtárban vannak,
 a csomag nem tartalmaz adatot.
EOF_CTRL

# A menü és az ikongyorsítótár frissítése (háttérben, hibára sem áll le a telepítés)
cat > "$PKG/DEBIAN/postinst" <<'EOF_POST'
#!/bin/sh
if [ "$1" = configure ]; then
    (
        command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications
        command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor
        for c in kbuildsycoca6 kbuildsycoca5; do
            command -v "$c" >/dev/null 2>&1 && { nohup "$c" >/dev/null 2>&1 & break; }
        done
    ) >/dev/null 2>&1 || true
fi
exit 0
EOF_POST
chmod 755 "$PKG/DEBIAN/postinst"

find "$PKG" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$PKG" -type f -name "*.pyc" -delete
find "$PKG" -type d -exec chmod 755 {} \;
find "$PKG" -type f -exec chmod 644 {} \;
chmod 755 "$PKG/usr/bin/$PACKAGE_NAME" "$PKG/DEBIAN/postinst"

OUTPUT_FILE="$DIST_DIR/$PACKAGE_NAME.deb"
dpkg-deb --root-owner-group -Zgzip --build "$PKG" "$OUTPUT_FILE"
echo
echo "Elkészült:"
echo "$OUTPUT_FILE"
