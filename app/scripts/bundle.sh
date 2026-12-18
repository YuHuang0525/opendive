#!/bin/sh
# Build OpenDive.app and FixtureApp.app into app/build/.
#
#   scripts/bundle.sh                  release build, ad-hoc signature
#   OPENDIVE_CONFIG=debug scripts/bundle.sh debug build (faster, smaller disk use)
#   OPENDIVE_SIGN_ID="Developer ID Application: Name (TEAMID)" scripts/bundle.sh
#                                      Developer ID signature with hardened runtime
#                                      and a secure timestamp (ready to notarize)
#   OPENDIVE_LOCAL_SIGN=1 scripts/bundle.sh
#                                      stable self-signed identity from
#                                      local-identity.sh, so macOS keeps the app's
#                                      privacy permissions across rebuilds (this Mac only).
#                                      Once that identity exists it is used by default:
#                                      an ad-hoc build in between gets a permission of its
#                                      own that no later build can use. OPENDIVE_LOCAL_SIGN=0
#                                      forces an ad-hoc signature.
#
# Notarization is a separate, manual step (xcrun notarytool); this script never
# uploads anything.
set -eu
cd "$(dirname "$0")/.."

CONFIG="${OPENDIVE_CONFIG:-release}"
SIGN_ID="${OPENDIVE_SIGN_ID:-}"
OUT="build"
# A secure timestamp needs a certificate Apple's timestamp server accepts; a local one has none.
TIMESTAMP="--timestamp"
SIGN_KC=""
# The user's keychain search list, one path per line, without the quotes
# `security list-keychains` prints around each.
keychains() { security list-keychains -d user | sed -e 's/^[[:space:]]*"//' -e 's/"[[:space:]]*$//'; }
# Set the search list to the paths on stdin, each one argument (never eval).
set_keychains() {
  set --
  while IFS= read -r kc; do
    [ -n "$kc" ] && set -- "$@" "$kc"
  done
  security list-keychains -d user -s "$@"
}
LOCAL_SIGN="${OPENDIVE_LOCAL_SIGN:-}"
if [ -z "$LOCAL_SIGN" ] && [ -f "$HOME/Library/Keychains/opendive-signing.keychain-db" ] \
  && [ -f "$HOME/Library/Application Support/OpenDive/signing-keychain.pass" ]; then
  LOCAL_SIGN=1
fi
if [ -z "$SIGN_ID" ] && [ "$LOCAL_SIGN" = 1 ]; then
  # Read before local-identity.sh: creating its keychain adds it to the list.
  OLD_KCS="$(keychains)"
  trap 'printf "%s\n" "$OLD_KCS" | set_keychains' EXIT
  SIGN_ID="$(scripts/local-identity.sh)"
  TIMESTAMP="--timestamp=none"
  SIGN_KC="$HOME/Library/Keychains/opendive-signing.keychain-db"
  # codesign only finds identities on the user's keychain search list, so add
  # the signing keychain while this script runs; the trap puts the list back.
  printf '%s\n%s\n' "$OLD_KCS" "$SIGN_KC" | set_keychains
fi

sign() {
  if [ -n "$SIGN_KC" ]; then codesign --keychain "$SIGN_KC" "$@"; else codesign "$@"; fi
}

echo "==> swift build -c $CONFIG (OpenDiveApp, FixtureApp, opendive-client)"
swift build -c "$CONFIG" --product OpenDiveApp
swift build -c "$CONFIG" --product FixtureApp
swift build -c "$CONFIG" --product opendive-client
BIN="$(swift build -c "$CONFIG" --show-bin-path)"

make_app() {
  name="$1"; exe="$2"; plist="$3"; ents="$4"; icon="${5:-}"
  app="$OUT/$name.app"
  rm -rf "$app"
  mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
  cp "$BIN/$exe" "$app/Contents/MacOS/$name"
  cp "$plist" "$app/Contents/Info.plist"
  if [ -n "$icon" ]; then
    cp "$icon" "$app/Contents/Resources/$(basename "$icon")"
  fi
  printf 'APPL????' > "$app/Contents/PkgInfo"
  if [ -n "$SIGN_ID" ]; then
    sign --force --options runtime "$TIMESTAMP" --entitlements "$ents" --sign "$SIGN_ID" "$app"
  else
    codesign --force --options runtime --entitlements "$ents" --sign - "$app"
  fi
  codesign --verify --strict "$app"
  echo "    built $app ($(codesign -dv "$app" 2>&1 | grep -E '^(Identifier|Signature)' | tr '\n' ' '))"
}

mkdir -p "$OUT"
make_app "OpenDive" OpenDiveApp Resources/OpenDive-Info.plist Resources/OpenDive.entitlements Resources/AppIcon.icns
make_app "FixtureApp" FixtureApp Resources/FixtureApp-Info.plist Resources/FixtureApp.entitlements
# Headless client next to the apps, same signature.
cp "$BIN/opendive-client" "$OUT/opendive-client"
if [ -n "$SIGN_ID" ]; then
  sign --force --options runtime "$TIMESTAMP" --sign "$SIGN_ID" "$OUT/opendive-client"
else
  codesign --force --options runtime --sign - "$OUT/opendive-client"
fi

plutil -lint "$OUT/OpenDive.app/Contents/Info.plist" "$OUT/FixtureApp.app/Contents/Info.plist" >/dev/null
echo "==> done: $OUT/OpenDive.app $OUT/FixtureApp.app $OUT/opendive-client"
if [ -z "$SIGN_ID" ]; then
  echo "    ad-hoc signed; set OPENDIVE_SIGN_ID to sign with a Developer ID (then notarize with xcrun notarytool)"
  echo "    rebuilding drops macOS permissions; OPENDIVE_LOCAL_SIGN=1 (make app-stable) keeps them"
fi
