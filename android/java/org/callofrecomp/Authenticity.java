package org.callofrecomp;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import java.security.MessageDigest;
import java.util.Locale;

/**
 * Tells an official APK from one that somebody modified and signed again.
 *
 * Changing anything inside an APK breaks its signature, and only the project's key can produce
 * this certificate. The check only warns; it never blocks the app: building your own copy from
 * the source is allowed (GPL). Forks signed with another key should put their own digest here.
 */
final class Authenticity {
    private Authenticity() { }
    /** SHA-256 of the certificate that signs the releases on GitHub (0.2.5 and later). */
    static final String CERTIFICATE = "c10976b31e22732e3d20da2022165895515535411aef2e2044d81e2bc8c4e9b3";

    /** True only when the signature was read and is not ours; a failed read never accuses anyone. */
    static boolean altered(Context context) {
        try {
            Signature[] signers = signers(context);
            if (signers == null || signers.length == 0) return false;
            byte[][] certificates = new byte[signers.length][];
            for (int i = 0; i < signers.length; i++) certificates[i] = signers[i].toByteArray();
            return !official(certificates, CERTIFICATE);
        } catch (Exception e) { return false; }
    }
    @SuppressWarnings("deprecation")  // GET_SIGNATURES is the only option on Android 8
    private static Signature[] signers(Context context) throws PackageManager.NameNotFoundException {
        PackageManager manager = context.getPackageManager();
        if (Build.VERSION.SDK_INT >= 28) {
            PackageInfo info = manager.getPackageInfo(context.getPackageName(), PackageManager.GET_SIGNING_CERTIFICATES);
            return info.signingInfo == null ? null : info.signingInfo.getApkContentsSigners();
        }
        return manager.getPackageInfo(context.getPackageName(), PackageManager.GET_SIGNATURES).signatures;
    }
    /** Exactly one signer, and it is the expected one. */
    static boolean official(byte[][] certificates, String expected) throws Exception {
        return certificates.length == 1 && sha256(certificates[0]).equals(expected);
    }
    static String sha256(byte[] data) throws Exception {
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data)) hex.append(String.format(Locale.ROOT, "%02x", b));
        return hex.toString();
    }
}
