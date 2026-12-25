#!/usr/bin/env bash
set -euo pipefail
APK="${1:?provide APK path}"
SDK="${ANDROID_HOME:?ANDROID_HOME required}"
TOOLS="$SDK/cmdline-tools/latest/bin"
ADB="$SDK/platform-tools/adb"
EMULATOR="$SDK/emulator/emulator"
IMAGE="system-images;android-34;google_apis;x86_64"
PACKAGE=ua.omnifactory.control.mobile
AVD=omni-control-launch
LOGDIR="${RUNNER_TEMP:-/tmp}/omni-control-smoke"
export ANDROID_USER_HOME="${RUNNER_TEMP:-/tmp}/omni-control-android-user"
export ANDROID_AVD_HOME="${RUNNER_TEMP:-/tmp}/omni-control-avd"
mkdir -p "$LOGDIR" "$ANDROID_USER_HOME" "$ANDROID_AVD_HOME"
test -c /dev/kvm || { echo "Android emulator runner lacks /dev/kvm"; exit 1; }
sudo chmod a+rw /dev/kvm
adb() { timeout 15 "$ADB" "$@"; }
cleanup() {
  adb logcat -d -b crash > "$LOGDIR/crash.txt" 2>&1 || true
  adb logcat -d -t 600 > "$LOGDIR/recent-logcat.txt" 2>&1 || true
  adb shell dumpsys activity activities > "$LOGDIR/activities.txt" 2>&1 || true
  tail -80 "$LOGDIR/emulator.log" 2>/dev/null || true
  cat "$LOGDIR/crash.txt" || true
  grep -E "AndroidRuntime|chromium.*CONSOLE|FATAL EXCEPTION" "$LOGDIR/recent-logcat.txt" | tail -80 || true
  adb emu kill >/dev/null 2>&1 || true
}
trap cleanup EXIT
set +e +o pipefail
yes | timeout 480 "$TOOLS/sdkmanager" --sdk_root="$SDK" --install emulator "$IMAGE"
install_rc=${PIPESTATUS[1]}
set -e -o pipefail
test "$install_rc" -eq 0
"$EMULATOR" -accel-check
echo no | timeout 60 "$TOOLS/avdmanager" create avd --force --name "$AVD" --package "$IMAGE" --path "$ANDROID_AVD_HOME/$AVD.avd"
test -f "$ANDROID_AVD_HOME/$AVD.ini"
"$EMULATOR" -list-avds | grep -Fx "$AVD"
"$EMULATOR" -avd "$AVD" -no-window -no-audio -no-boot-anim -no-snapshot -gpu swiftshader_indirect -memory 2048 -cores 2 > "$LOGDIR/emulator.log" 2>&1 &
timeout 240 "$ADB" wait-for-device
for i in $(seq 1 120); do
  [ "$(adb shell getprop sys.boot_completed | tr -d '\r')" = 1 ] && break
  sleep 2
done
test "$(adb shell getprop sys.boot_completed | tr -d '\r')" = 1
adb shell input keyevent 82
timeout 60 "$ADB" install "$APK"
adb logcat -c
adb shell am start -W -n "$PACKAGE/.MainActivity" | tee "$LOGDIR/start.txt"
grep -F 'Status: ok' "$LOGDIR/start.txt"
sleep 8
adb shell pidof "$PACKAGE" | grep -E '[0-9]+'
adb shell dumpsys activity activities | grep -E '(mResumedActivity|topResumedActivity).*ua\.omnifactory\.control\.mobile'
for i in $(seq 1 5); do
  adb shell uiautomator dump /sdcard/control-smoke.xml >/dev/null 2>&1 || true
  adb pull /sdcard/control-smoke.xml "$LOGDIR/ui.xml" >/dev/null 2>&1 || true
  if [ -s "$LOGDIR/ui.xml" ] && grep -Eiq 'text="(Sign in|Войти|Увійти|Demo|Демо)' "$LOGDIR/ui.xml"; then break; fi
  sleep 3
done
test -s "$LOGDIR/ui.xml"
grep -Eiq 'text="(Sign in|Войти|Увійти|Demo|Демо)' "$LOGDIR/ui.xml"
adb logcat -d -b crash > "$LOGDIR/crash.txt"
if grep -F "Process: $PACKAGE" "$LOGDIR/crash.txt"; then cat "$LOGDIR/crash.txt"; exit 1; fi
echo "OmniFactory Control APK reached its actual local sign-in UI on Android 14."
