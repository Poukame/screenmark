#!/usr/bin/env bash
# Build Screenmark-x86_64_v<version>.AppImage (portable Python 3.12 + PyQt6 bundled) and the
# .sha256 file that in-app updates check it against. Publish both with the release.
set -euo pipefail
cd "$(dirname "$0")"

PY=${PY:-.venv/bin/python}
if [ ! -x "$PY" ]; then
    python3 -m venv .venv
    PY=.venv/bin/python
fi
"$PY" -m pip install -q --upgrade pip build python-appimage PyQt6 python-xlib

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)
[ -n "$VERSION" ] || { echo "Could not read the version from pyproject.toml" >&2; exit 1; }

rm -rf build/bdist.* build/lib build/recipe dist     # not all of build: the Flatpak is there too
"$PY" -m build --wheel --outdir dist >/dev/null
# pip records the wheel's path inside the bundle: install it from a neutral
# location so the local folder name and username don't end up in the AppImage
WHEELDIR=/tmp/screenmark-wheel
rm -rf "$WHEELDIR" && mkdir -p "$WHEELDIR"
cp dist/screenmark-*.whl "$WHEELDIR/"
WHEEL=$(ls "$WHEELDIR"/screenmark-*.whl)

RECIPE=build/recipe
mkdir -p "$RECIPE"
cp packaging/appimage/screenmark.desktop "$RECIPE/"
cp packaging/appimage/screenmark.appdata.xml "$RECIPE/"
# -P: never import from the folder the AppImage is started in, such as Downloads
cat > "$RECIPE/entrypoint.sh" <<'EOF'
{{ python-executable }} -s -P -m screenmark "$@"
EOF
printf '%s\n' "$WHEEL" > "$RECIPE/requirements.txt"

# render the icon from the same code the app uses
QT_QPA_PLATFORM=offscreen "$PY" -c "
import sys; from PyQt6.QtWidgets import QApplication; app = QApplication(sys.argv)
from screenmark.icon import draw_icon; draw_icon(256).save('$RECIPE/screenmark.png')"

"$PY" -m python_appimage build app -p 3.12 -n Screenmark "$RECIPE"
# python-appimage may name the file after a desktop action; normalise it
OUT=$(ls -t ./*-x86_64.AppImage | head -1)
NAME=Screenmark-x86_64_v$VERSION.AppImage
mv -f "$OUT" "dist/$NAME"
(cd dist && sha256sum "$NAME" > "$NAME.sha256")
ls -lh dist/*.AppImage*
