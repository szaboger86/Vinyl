#!/usr/bin/env bash
# Vinyl – .deb csomag készítése (a PyStudio Mini build_deb.sh mintájára).
#
# Futtatás: bash packaging/deb/build_deb.sh   (vagy a Build and Backup programból)
# Kimenet:  build/vinyl.deb  és a "==> Built:" sor
# Telepítés: sudo apt install ./build/vinyl.deb
#
# A csomag a RENDSZER Python-csomagjait használja (python3-pyside6.*, python3-mpv,
# python3-mutagen, python3-numpy), nem a fejlesztői .venv pip-es csomagjait.
#
# A zenetár, a beállítások és a cache NEM kerülnek a csomagba: ezek a felhasználó
# könyvtáraiban vannak, az ág APP_ID-je szerinti mappában (lásd app_paths.py).
set -euo pipefail

APP_NAME="vinyl"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_DIR="$ROOT_DIR/build"

CONTROL_TEMPLATE="$ROOT_DIR/packaging/deb/control.in"
DESKTOP_FILE="$ROOT_DIR/packaging/deb/vinyl.desktop"

VERSION="$(
  cd "$ROOT_DIR" && python3 - <<'PY'
from app_version import APP_VERSION
print(APP_VERSION)
PY
)"

ARCH="all"
PKG_DIR="$BUILD_DIR/${APP_NAME}_${VERSION}_${ARCH}"

# A végleges kimeneti .deb fájl -- MINDIG fix nevű, verziószám nélkül,
# hogy a telepítő parancs soha ne változzon.
DEB_FILE="$BUILD_DIR/${APP_NAME}.deb"

echo "==> Root: $ROOT_DIR"
echo "==> Version: $VERSION"
echo "==> Package dir: $PKG_DIR"
echo "==> Output deb: $DEB_FILE"

for required in "$CONTROL_TEMPLATE" "$DESKTOP_FILE"; do
  if [ ! -f "$required" ]; then
    echo "HIBA: hiányzik: $required" >&2
    exit 1
  fi
done

rm -rf "$PKG_DIR"

mkdir -p "$PKG_DIR/DEBIAN"
mkdir -p "$PKG_DIR/usr/share/$APP_NAME"
mkdir -p "$PKG_DIR/usr/bin"
mkdir -p "$PKG_DIR/usr/share/applications"
mkdir -p "$PKG_DIR/usr/share/icons/hicolor/256x256/apps"

sed -e "s/@VERSION@/$VERSION/g" -e "s/@ARCH@/$ARCH/g" "$CONTROL_TEMPLATE" > "$PKG_DIR/DEBIAN/control"

# Csak a futáshoz szükséges fájlok kerülnek a csomagba (engedélyező lista).
# Minden más - fejlesztői fájlok (.venv, .claude, requirements.txt, readme.md,
# teszt.md, packaging/, build/ ...) - kimarad. Ha a program futás közben új
# gyökérszintű fájlt/mappát kezd használni, IDE kell felvenni.
PACKAGE_CONTENT=(
  "main.py"
  "app_version.py"
  "app_paths.py"
  "library"
  "player"
  "ui"
)

for item in "${PACKAGE_CONTENT[@]}"; do
  if [ ! -e "$ROOT_DIR/$item" ]; then
    echo "HIBA: hiányzik a csomagolandó elem: $ROOT_DIR/$item" >&2
    exit 1
  fi
done

rsync -a \
  --exclude "__pycache__" \
  --exclude "*.pyc" \
  "${PACKAGE_CONTENT[@]/#/$ROOT_DIR/}" "$PKG_DIR/usr/share/$APP_NAME/"

cp "$DESKTOP_FILE" "$PKG_DIR/usr/share/applications/$APP_NAME.desktop"

# Ikon: a program kódból rajzolja (ui/icons.py), ezért nincs külön képfájl a
# forrásban; a menübejegyzéshez innen mentjük ki PNG-be, hogy mindig egyezzen.
(
  cd "$ROOT_DIR" && QT_QPA_PLATFORM=offscreen python3 - "$PKG_DIR/usr/share/icons/hicolor/256x256/apps/$APP_NAME.png" <<'PY'
import sys
from PySide6.QtGui import QGuiApplication
app = QGuiApplication([])
from ui.icons import app_icon
if not app_icon().pixmap(256, 256).save(sys.argv[1], "PNG"):
    sys.exit("HIBA: az ikon mentése nem sikerült")
PY
)

# MEGJEGYZÉS: ez a csomag tudatosan NEM tartalmaz APT szoftverforrást.
# A telepítés helyi .deb-ből történik (pl. a Build and Backup programmal):
#   sudo apt install ./build/vinyl.deb

cat > "$PKG_DIR/usr/bin/$APP_NAME" <<EOF_BIN
#!/usr/bin/env bash
exec python3 /usr/share/$APP_NAME/main.py "\$@"
EOF_BIN

find "$PKG_DIR" -type d -exec chmod 755 {} \;
find "$PKG_DIR" -type f -exec chmod 644 {} \;
chmod 755 "$PKG_DIR/DEBIAN"
chmod 644 "$PKG_DIR/DEBIAN/control"
chmod +x "$PKG_DIR/usr/bin/$APP_NAME"

dpkg-deb --root-owner-group -Zgzip --build "$PKG_DIR" "$DEB_FILE"

echo "==> Built: $DEB_FILE"
