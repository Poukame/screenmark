#!/usr/bin/env bash
# Build build/flatpak-repo, the Flatpak repository to publish, holding only this version.
# Set GPG_KEY to the ID of the signing key to sign it; without it, it is for local tests only.
set -euo pipefail
cd "$(dirname "$0")"

APP_ID=io.github.poukame.Screenmark
BRANCH=stable
MANIFEST=packaging/flatpak/$APP_ID.yml
METAINFO=packaging/flatpak/$APP_ID.metainfo.xml
APP_DIR=build/flatpak-app
REPO=build/flatpak-repo
MAX_MB=900                  # GitHub Pages allows 1 GB
GPG_KEY=${GPG_KEY:-}

fail() { echo "$*" >&2; exit 1; }

command -v flatpak >/dev/null || fail "flatpak is missing: install it with your package manager."
for ref in org.flatpak.Builder//stable org.kde.Platform//6.11 org.kde.Sdk//6.11 \
           com.riverbankcomputing.PyQt.BaseApp//6.11; do
    flatpak info "$ref" >/dev/null 2>&1 ||
        fail "$ref is missing. Run: flatpak install --user flathub $ref"
done
if [ -n "$GPG_KEY" ]; then
    command -v gpg >/dev/null || fail "gpg is missing: install it with your package manager."
    gpg --list-secret-keys "$GPG_KEY" >/dev/null 2>&1 || fail "No secret key for GPG_KEY=$GPG_KEY."
fi

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)
[ -n "$VERSION" ] || fail "Could not read the version from pyproject.toml"
RELEASE=$(sed -n 's/.*<release version="\([^"]*\)".*/\1/p' "$METAINFO" | head -1)
[ "$RELEASE" = "$VERSION" ] ||
    fail "The first release in $METAINFO is $RELEASE, not $VERSION: add this version."

rm -rf "$APP_DIR" "$REPO"
mkdir -p build
# rofiles-fuse, which only protects the cache, cannot start in the Builder's sandbox on every system.
flatpak run org.flatpak.Builder --user --disable-rofiles-fuse --default-branch="$BRANCH" \
    --subject="Screenmark $VERSION" --repo="$REPO" "$APP_DIR" "$MANIFEST"

# Sign here, not in the Builder: its sandbox cannot see the key.
if [ -n "$GPG_KEY" ]; then
    flatpak build-sign --gpg-sign="$GPG_KEY" "$REPO" "$APP_ID" "$BRANCH"
fi
flatpak build-update-repo --title=Screenmark --default-branch="$BRANCH" \
    ${GPG_KEY:+--gpg-sign="$GPG_KEY"} "$REPO"

SIZE_MB=$(($(du -sb "$REPO" | cut -f1) / 1000000))
[ "$SIZE_MB" -le "$MAX_MB" ] || fail "$REPO takes $SIZE_MB MB, more than $MAX_MB MB."
echo "Screenmark $VERSION: $REPO, $SIZE_MB MB, $([ -n "$GPG_KEY" ] && echo signed || echo "not signed")"
