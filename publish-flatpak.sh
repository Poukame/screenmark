#!/usr/bin/env bash
# Publish build/flatpak-repo on GitHub Pages. It replaces all that the gh-pages branch of
# origin holds and touches nothing else. Asks before pushing.
# Use the same GPG_KEY as for build-flatpak.sh: GPG_KEY=<key ID> ./publish-flatpak.sh
set -euo pipefail
cd "$(dirname "$0")"

APP_ID=io.github.poukame.Screenmark
URL=https://poukame.github.io/screenmark
HOMEPAGE=https://github.com/Poukame/screenmark
REPO=build/flatpak-repo
SITE=build/flatpak-site
WORK=build/flatpak-publish      # temporary; not in /tmp, which the Builder's sandbox cannot see
GPG_KEY=${GPG_KEY:-}
# All that build-flatpak.sh puts in the repository, sorted.
REFS="app/$APP_ID/x86_64/stable
appstream/x86_64
appstream2/x86_64"

fail() { echo "$*" >&2; exit 1; }

[ -f "$REPO/summary" ] || fail "$REPO is missing: run GPG_KEY=<key ID> ./build-flatpak.sh first."
[ -n "$GPG_KEY" ] || fail "Set GPG_KEY to the ID of the key that signed $REPO."
[ "$(gpg --list-keys --with-colons "$GPG_KEY" 2>/dev/null | grep -c ^pub)" = 1 ] ||
    fail "GPG_KEY=$GPG_KEY is not exactly one key."
[ "$(cd "$REPO/refs/heads" && find . -type f -printf '%P\n' | LC_ALL=C sort)" = "$REFS" ] ||
    fail "$REPO does not hold exactly the app and its app lists: build it again."

rm -rf "$SITE" "$WORK"
mkdir -p "$SITE" "$WORK"
trap 'rm -rf "$SITE" "$WORK"' EXIT
gpg --export --export-options export-minimal "$GPG_KEY" > "$WORK/key.gpg"

# Fetch as a user's Flatpak would, trusting only this key: the summary and every commit must
# be signed. The ostree command comes with the Builder.
ostree() { flatpak run --command=ostree org.flatpak.Builder --repo="$WORK/check" "$@"; }
ostree init --mode=archive
ostree remote add --gpg-import="$WORK/key.gpg" --set=gpg-verify=true \
    --set=gpg-verify-summary=true check "file://$PWD/$REPO" >/dev/null
for ref in $REFS; do
    ostree pull --commit-metadata-only check "$ref" >/dev/null ||
        fail "$REPO is not fully signed with $GPG_KEY ($ref or the summary): nothing was pushed."
done
# Current Flatpaks read the summary's index instead, which has a signature of its own. Without it
# they fall back to the summary without a word, so its absence has to be checked here.
if [ ! -f "$REPO/summary.idx" ] ||
    [ ! -f "$REPO/summaries/$(sha256sum < "$REPO/summary.idx" | cut -d' ' -f1).idx.sig" ] ||
    ! FLATPAK_USER_DIR=$PWD/$WORK/user flatpak --user remote-add --gpg-import="$WORK/key.gpg" \
        check "file://$PWD/$REPO"; then
    fail "$REPO is not fully signed with $GPG_KEY (the summary index): nothing was pushed."
fi
VERSION=$(ostree show "check:app/$APP_ID/x86_64/stable" | sed -n 's/^ *Screenmark \([0-9].*\)$/\1/p')
[ -n "$VERSION" ] || fail "Could not read the version of $REPO: nothing was pushed."

KEY=$(base64 -w0 "$WORK/key.gpg")
cp -r "$REPO" "$SITE/repo"
touch "$SITE/.nojekyll"         # or GitHub would leave out some files
cat > "$SITE/screenmark.flatpakrepo" <<EOF
[Flatpak Repo]
Title=Screenmark
Comment=Screen annotation and cursor highlighting for presentations
Homepage=$HOMEPAGE
Url=$URL/repo/
DefaultBranch=stable
GPGKey=$KEY
EOF
cat > "$SITE/screenmark.flatpakref" <<EOF
[Flatpak Ref]
Title=Screenmark
Name=$APP_ID
Branch=stable
IsRuntime=false
Url=$URL/repo/
Homepage=$HOMEPAGE
SuggestRemoteName=screenmark
RuntimeRepo=https://dl.flathub.org/repo/flathub.flatpakrepo
GPGKey=$KEY
EOF
cat > "$SITE/index.html" <<EOF
<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Screenmark Flatpak repository</title>
<h1>Screenmark</h1>
<p>Screen annotation and cursor highlighting for Linux (X11). To install the Flatpak:</p>
<pre>flatpak install --user $URL/screenmark.flatpakref</pre>
<p><a href="$HOMEPAGE">Screenmark on GitHub</a></p>
</html>
EOF

echo "Screenmark $VERSION, $(du -sh --apparent-size "$SITE" | cut -f1), signed with $GPG_KEY."
echo "This replaces the gh-pages branch of $(git remote get-url --push origin)"
[ -t 0 ] || fail "Not a terminal, so no way to confirm: nothing was pushed."
read -r -p "Publish? Type yes to confirm: " ANSWER || ANSWER=
[ "$ANSWER" = yes ] || fail "Nothing was pushed."

# One commit without history, made with an index of its own: the checkout is not touched.
# Not with "git add", which could change or skip files according to the user's git settings.
export GIT_INDEX_FILE=$PWD/$WORK/index
find "$SITE" -type f -printf '%P\n' > "$WORK/files"
sed "s|^|$SITE/|" "$WORK/files" | git hash-object -w --no-filters --stdin-paths |
    sed 's/^/100644 /' | paste - "$WORK/files" | git update-index --add --index-info
COMMIT=$(git commit-tree -m "Screenmark $VERSION" "$(git write-tree)")
git push --force --no-follow-tags origin "$COMMIT:refs/heads/gh-pages"
echo "Published. GitHub takes a few minutes to update $URL"
