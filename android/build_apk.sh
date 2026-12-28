#!/usr/bin/env bash
set -euo pipefail

# Deterministic Android APK builder for NEXUS-01 using Android SDK 35
# Uses: aapt2, javac (-source 1.8 -target 1.8 + core-lambda-stubs.jar), d8, zipalign, apksigner

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

SDK_ROOT="${ANDROID_HOME:-/opt/android-sdk}"
BUILD_TOOLS="${SDK_ROOT}/build-tools/35.0.0"
PLATFORM_JAR="${SDK_ROOT}/platforms/android-35/android.jar"
LAMBDA_STUBS="${BUILD_TOOLS}/core-lambda-stubs.jar"

AAPT2="${BUILD_TOOLS}/aapt2"
D8="${BUILD_TOOLS}/d8"
ZIPALIGN="${BUILD_TOOLS}/zipalign"
APKSIGNER="${BUILD_TOOLS}/apksigner"

for tool in "$AAPT2" "$D8" "$ZIPALIGN" "$APKSIGNER" "$PLATFORM_JAR" "$LAMBDA_STUBS"; do
  if [[ ! -e "$tool" ]]; then
    echo "ERROR: Missing required Android SDK tool/file: $tool" >&2
    exit 1
  fi
done

BUILD_DIR="${SCRIPT_DIR}/build"
DIST_DIR="${SCRIPT_DIR}/dist"
KEYSTORE="${SCRIPT_DIR}/debug.keystore"

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/compiled_res" "$BUILD_DIR/gen" "$BUILD_DIR/classes" "$BUILD_DIR/dex" "$DIST_DIR"

# Copy latest PWA icon into Android mipmap launcher resources
mkdir -p "${SCRIPT_DIR}/res/mipmap-xxhdpi"
if [[ -f "${PROJECT_ROOT}/frontend/icons/icon-192.png" ]]; then
  cp "${PROJECT_ROOT}/frontend/icons/icon-192.png" "${SCRIPT_DIR}/res/mipmap-xxhdpi/ic_launcher.png"
fi

echo "[1/6] Compiling resources with aapt2..."
"$AAPT2" compile --dir "${SCRIPT_DIR}/res" -o "$BUILD_DIR/compiled_res.zip"

echo "[2/6] Linking resources & generating R.java..."
"$AAPT2" link \
  -o "$BUILD_DIR/base.apk" \
  -I "$PLATFORM_JAR" \
  --manifest "${SCRIPT_DIR}/AndroidManifest.xml" \
  --java "$BUILD_DIR/gen" \
  --auto-add-overlay \
  "$BUILD_DIR/compiled_res.zip"

echo "[3/6] Compiling Java sources (JDK 21 -> Java 8 bytecode with core-lambda-stubs)..."
mapfile -t JAVA_FILES < <(find "${SCRIPT_DIR}/src" "$BUILD_DIR/gen" -name "*.java" | sort)
javac \
  -source 1.8 -target 1.8 \
  -bootclasspath "${PLATFORM_JAR}:${LAMBDA_STUBS}" \
  -classpath "${PLATFORM_JAR}:${LAMBDA_STUBS}" \
  -d "$BUILD_DIR/classes" \
  "${JAVA_FILES[@]}"

echo "[4/6] Converting bytecode to classes.dex with d8..."
mapfile -t CLASS_FILES < <(find "$BUILD_DIR/classes" -name "*.class" | sort)
"$D8" \
  --lib "$PLATFORM_JAR" \
  --min-api 24 \
  --output "$BUILD_DIR/dex" \
  "${CLASS_FILES[@]}"

echo "[5/6] Packaging classes.dex & running zipalign..."
cp "$BUILD_DIR/base.apk" "$BUILD_DIR/unaligned.apk"
(cd "$BUILD_DIR/dex" && zip -q -j "$BUILD_DIR/unaligned.apk" classes.dex)
"$ZIPALIGN" -f -p 4 "$BUILD_DIR/unaligned.apk" "$BUILD_DIR/aligned.apk"

echo "[6/6] Signing & verifying APK..."
if [[ ! -f "$KEYSTORE" ]]; then
  keytool -genkeypair -v \
    -keystore "$KEYSTORE" \
    -alias nexus01 \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -storepass android \
    -keypass android \
    -dname "CN=NEXUS-01, OU=Autonomous, O=NEXUS, L=Local, S=Local, C=IN" >/dev/null 2>&1
fi

OUTPUT_APK="${DIST_DIR}/NEXUS-01.apk"
"$APKSIGNER" sign \
  --ks "$KEYSTORE" \
  --ks-key-alias nexus01 \
  --ks-pass pass:android \
  --key-pass pass:android \
  --out "$OUTPUT_APK" \
  "$BUILD_DIR/aligned.apk"

"$ZIPALIGN" -c 4 "$OUTPUT_APK"
"$APKSIGNER" verify --verbose "$OUTPUT_APK" | head -n 20
ls -lh "$OUTPUT_APK"
echo "SUCCESS: Built and verified ${OUTPUT_APK}"
