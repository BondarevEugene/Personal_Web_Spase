package ua.omnifactory.control.mobile;

import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.Locale;

/** Private signing key is non-exportable and unique to this app installation. */
@CapacitorPlugin(name = "ControlDevice")
public class ControlDevicePlugin extends Plugin {
    private static final String ALIAS = "omni_control_device_p256_v1";
    private static final int B64 = Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP;

    private KeyStore store() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        return ks;
    }

    @PluginMethod
    public synchronized void identity(PluginCall call) {
        try {
            KeyStore ks = store();
            if (!ks.containsAlias(ALIAS)) {
                if (!Boolean.TRUE.equals(call.getBoolean("create", false))) {
                    JSObject none = new JSObject();
                    none.put("available", false);
                    call.resolve(none);
                    return;
                }
                KeyPairGenerator generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
                generator.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_SHA256).build());
                generator.generateKeyPair();
                ks = store();
            }
            byte[] encoded = ks.getCertificate(ALIAS).getPublicKey().getEncoded();
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(encoded);
            StringBuilder id = new StringBuilder(64);
            for (byte v : hash) id.append(String.format(Locale.ROOT, "%02x", v & 255));
            String label = (Build.MANUFACTURER + " " + Build.MODEL).replaceAll("[\\p{Cntrl}]", "").trim();
            JSObject result = new JSObject();
            result.put("available", true);
            result.put("device_key", Base64.encodeToString(encoded, B64));
            result.put("device_id", id.toString());
            result.put("device_label", label.isEmpty() ? "Android" : label.substring(0, Math.min(80, label.length())));
            call.resolve(result);
        } catch (Exception ignored) {
            call.reject("unavailable");
        }
    }

    @PluginMethod
    public synchronized void sign(PluginCall call) {
        String purpose = call.getString("purpose", "");
        String challenge = call.getString("challenge", "");
        if (!(purpose.equals("pair") || purpose.equals("renew")) || !challenge.matches("[A-Za-z0-9_-]{32}")) {
            call.reject("invalid"); return;
        }
        try {
            KeyStore ks = store();
            if (!ks.containsAlias(ALIAS)) { call.reject("unavailable"); return; }
            Signature signer = Signature.getInstance("SHA256withECDSA");
            signer.initSign((java.security.PrivateKey)ks.getKey(ALIAS, null));
            signer.update(("omni-control:" + purpose + ":" + challenge).getBytes(StandardCharsets.US_ASCII));
            JSObject result = new JSObject();
            result.put("signature", Base64.encodeToString(signer.sign(), B64));
            call.resolve(result);
        } catch (Exception ignored) {
            call.reject("unavailable");
        }
    }

    @PluginMethod
    public synchronized void clear(PluginCall call) {
        try {
            store().deleteEntry(ALIAS);
            call.resolve();
        } catch (Exception ignored) {
            call.reject("unavailable");
        }
    }
}
