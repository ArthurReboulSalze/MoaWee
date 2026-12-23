import com.android.apksig.ApkSigner;
import com.android.apksig.ApkVerifier;
import java.io.File;
import java.io.FileInputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.X509Certificate;
import java.util.List;

/** java -cp apksig.jar Sign.java key.p12 password-file in.apk out.apk */
public class Sign {
    public static void main(String[] a) throws Exception {
        char[] password = Files.readString(Path.of(a[1])).trim().toCharArray();
        KeyStore keys = KeyStore.getInstance("PKCS12");
        try (FileInputStream file = new FileInputStream(a[0])) { keys.load(file, password); }
        ApkSigner.SignerConfig who = new ApkSigner.SignerConfig.Builder("moawee",
            (PrivateKey) keys.getKey("moawee", password), List.of((X509Certificate) keys.getCertificate("moawee"))).build();
        File out = new File(a[3]);
        new ApkSigner.Builder(List.of(who)).setInputApk(new File(a[2])).setOutputApk(out)
            .setV1SigningEnabled(false).setV2SigningEnabled(true).setV3SigningEnabled(true).build().sign();
        ApkVerifier.Result seen = new ApkVerifier.Builder(out).build().verify();
        if (!seen.isVerified()) throw new IllegalStateException(out + ": " + seen.getErrors());
    }
}
