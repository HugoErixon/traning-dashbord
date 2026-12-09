#!/usr/bin/env bash
# Bygger en signerad Trainyze-APK att dela ut (t.ex. till testare) och en AAB för Google Play.
# Användning: ./bygg.sh            -> dist/trainyze-<version>.apk och .aab
set -euo pipefail
cd "$(dirname "$0")"

# JDK och Android SDK installerades i hemkatalogen (se README.md), använd dem om inget annat är satt.
if [ -z "${JAVA_HOME:-}" ]; then
  JAVA_HOME=$(ls -d "$HOME"/.local/jdk/jdk-21* 2>/dev/null | head -1 || true)
  export JAVA_HOME
fi
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
export PATH="$JAVA_HOME/bin:$PATH"

if [ ! -f "$HOME/.trainyze-android/keystore.properties" ]; then
  echo "Saknar ~/.trainyze-android/keystore.properties (signeringsnyckeln). Se README.md." >&2
  exit 1
fi

[ -d node_modules ] || npm ci
npx cap sync android

(cd android && ./gradlew --quiet assembleRelease bundleRelease)

version=$(grep -m1 'versionName' android/app/build.gradle | sed -E 's/.*"(.*)".*/\1/')
code=$(grep -m1 -E '^\s*versionCode [0-9]+' android/app/build.gradle | grep -oE '[0-9]+')
mkdir -p dist
cp android/app/build/outputs/apk/release/app-release.apk "dist/trainyze-$version-$code.apk"
cp android/app/build/outputs/bundle/release/app-release.aab "dist/trainyze-$version-$code.aab"
echo "Klart:"
ls -lh dist/trainyze-"$version-$code".*
