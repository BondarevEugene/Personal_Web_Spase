package ua.omnifactory.control.mobile;

import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.security.MessageDigest;
import java.util.Locale;

@CapacitorPlugin(name = "ControlRelease")
public class ControlReleasePlugin extends Plugin {
    @PluginMethod
    public void installedInfo(PluginCall call) {
        try {
            String pkg = getContext().getPackageName();
            PackageManager manager = getContext().getPackageManager();
            int flag = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
            PackageInfo info = manager.getPackageInfo(pkg, flag);
            Signature[] signatures;
            if (Build.VERSION.SDK_INT >= 28) {
                if (info.signingInfo == null) { call.reject("unavailable"); return; }
                signatures = info.signingInfo.getApkContentsSigners();
            } else {
                signatures = info.signatures;
            }
            if (signatures == null || signatures.length != 1) { call.reject("unavailable"); return; }
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(signatures[0].toByteArray());
            StringBuilder hex = new StringBuilder(64);
            for (byte value : digest) hex.append(String.format(Locale.ROOT, "%02x", value & 0xff));
            JSObject result = new JSObject();
            result.put("package", pkg);
            result.put("version_code", Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode);
            result.put("version_name", info.versionName);
            result.put("signer_sha256", hex.toString());
            call.resolve(result);
        } catch (Exception ignored) {
            call.reject("unavailable");
        }
    }
}
