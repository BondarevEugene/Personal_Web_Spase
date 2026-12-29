"""Apply verified package settings to the generated Capacitor Android template."""
from pathlib import Path
import json
import re
from shutil import copyfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
MAIN = ANDROID / "app/src/main"
RES = MAIN / "res"
manifest = MAIN / "AndroidManifest.xml"
text = manifest.read_text()
assert 'android:allowBackup=' in text
text = text.replace('android:allowBackup="true"', 'android:allowBackup="false"')
if "android:usesCleartextTraffic=" not in text:
    text = text.replace('android:allowBackup="false"', 'android:allowBackup="false"\n        android:usesCleartextTraffic="false"')
assert 'android:allowBackup="false"' in text and 'android:usesCleartextTraffic="false"' in text
manifest.write_text(text)
activity = MAIN / "java/ua/omnifactory/control/mobile/MainActivity.java"
activity.write_text("""package ua.omnifactory.control.mobile;

import android.os.Bundle;
import android.view.WindowManager;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(ControlReleasePlugin.class);
        registerPlugin(ControlDevicePlugin.class);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        super.onCreate(savedInstanceState);
    }
}
""")
copyfile(ROOT / "native/ControlReleasePlugin.java", activity.parent / "ControlReleasePlugin.java")
copyfile(ROOT / "native/ControlDevicePlugin.java", activity.parent / "ControlDevicePlugin.java")
gradle = ANDROID / "app/build.gradle"
text = gradle.read_text()
release = json.loads((ROOT / "release-version.json").read_text())
assert type(release["version_code"]) is int and 0 < release["version_code"] <= 2_100_000_000
assert re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", release["version_name"])
text = re.sub(r"versionCode\s+\d+", f'versionCode {release["version_code"]}', text, count=1)
text = re.sub(r'versionName\s+"[^"]+"', f'versionName "{release["version_name"]}"', text, count=1)
if "debuggable false" not in text:
    assert "buildTypes {" in text
    text = text.replace("buildTypes {", "buildTypes {\n        debug { debuggable false }", 1)
gradle.write_text(text)
variables = ANDROID / "variables.gradle"
text = variables.read_text()
text = re.sub(r"minSdkVersion\s*=\s*\d+", "minSdkVersion = 26", text, count=1)
variables.write_text(text)

# Own Control icon, no GEN-OS brand resources or keys.
source = Image.new("RGB", (512, 512), "#15212d")
draw = ImageDraw.Draw(source)
draw.polygon([(256, 50), (462, 256), (256, 462), (50, 256)], fill="#202f43", outline="#93b8e9", width=12)
draw.line([(256, 135), (377, 256), (256, 377), (135, 256), (256, 135)], fill="#d6e6ff", width=13)
draw.line([(165, 256), (347, 256)], fill="#8ab6ef", width=12)
draw.line([(256, 165), (256, 347)], fill="#8ab6ef", width=12)
draw.ellipse((225, 225, 287, 287), fill="#f1c183")
for folder in RES.glob("mipmap-*"):
    for filename in folder.glob("*.png"):
        size = Image.open(filename).size
        if "foreground" in filename.name:
            canvas = Image.new("RGBA", size, (0, 0, 0, 0))
            side = round(min(size)*.58)
            icon = source.resize((side, side), Image.Resampling.LANCZOS)
            canvas.paste(icon, ((size[0]-side)//2, (size[1]-side)//2))
        else:
            canvas = source.resize(size, Image.Resampling.LANCZOS)
        canvas.save(filename)
for filename in RES.glob("drawable*/splash.png"):
    size = Image.open(filename).size
    canvas = Image.new("RGB", size, "#11171d")
    side = round(min(size)*.27)
    canvas.paste(source.resize((side, side), Image.Resampling.LANCZOS), ((size[0]-side)//2, (size[1]-side)//2))
    canvas.save(filename)
(RES / "values/ic_launcher_background.xml").write_text(
    '<?xml version="1.0" encoding="utf-8"?><resources><color name="ic_launcher_background">#11171d</color></resources>',
)
