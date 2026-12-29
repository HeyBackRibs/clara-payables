#!/bin/bash
# First run `npm ci --prefix mobile` from the repository root.
# iOS: macOS, Xcode with iOS Simulator SDK, CocoaPods.
# Android: JDK 17, Android SDK (ANDROID_HOME) with accepted licenses.
set -euo pipefail
cd "$(dirname "$0")/../mobile"

platform=${1-all}
if (( $# > 1 )) || [[ ! $platform =~ ^(ios|android|all)$ ]]; then
  echo "Usage: $0 [ios|android|all]" >&2
  exit 2
fi

# A failed rebuild must not leave an older demo at the advertised path.
[[ ! -L build ]] || { echo 'Refusing to write through a build symlink' >&2; exit 1; }
mkdir -p build
if [[ $platform != android ]]; then rm -rf build/ClaraDemo.app; fi
if [[ $platform != ios ]]; then rm -f build/ClaraDemo.apk; fi

export CI=true EXPO_NO_TELEMETRY=1 RCT_METRO_PORT=8081 RCT_NO_LAUNCH_PACKAGER=1
./node_modules/.bin/expo prebuild --platform "$platform" --no-install
arch=$(uname -m)
if [[ $platform != android ]]; then
  (cd ios && pod install)
  xcodebuild -quiet -workspace ios/ClaraDemo.xcworkspace -scheme ClaraDemo \
    -configuration Debug -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
    -derivedDataPath ios/build/DerivedData ONLY_ACTIVE_ARCH=YES ARCHS="$arch" build
  app=ios/build/DerivedData/Build/Products/Debug-iphonesimulator/ClaraDemo.app
  test -x "$app/ClaraDemo"
  codesign --verify "$app"
  ditto "$app" build/ClaraDemo.app
fi

if [[ $platform != ios ]]; then
  case "$arch" in
    arm64|aarch64) abi=arm64-v8a ;;
    x86_64) abi=x86_64 ;;
    *) echo "Unsupported emulator architecture: $arch" >&2; exit 1 ;;
  esac
  (cd android && NODE_ENV=development ./gradlew :app:assembleDebug --max-workers=6 \
    -PreactNativeArchitectures="$abi" -PreactNativeDevServerPort="$RCT_METRO_PORT")
  apk=android/app/build/outputs/apk/debug/app-debug.apk
  test -s "$apk"
  cp "$apk" build/ClaraDemo.apk
fi
