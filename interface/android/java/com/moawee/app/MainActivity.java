package com.moawee.app;

import android.app.Activity;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;

/** The window: the page of the interface, taken from the app itself. The page reaches nothing but the Bridge. */
public final class MainActivity extends Activity {
    // An address that leads nowhere: every request is answered below. Https, or the page gets no microphone.
    private static final String HOME = "https://moawee.localhost/";
    private static final String POLICY =
        "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src blob:; connect-src 'none'";
    private static final String MICROPHONE = "android.permission.RECORD_AUDIO";

    static { System.loadLibrary("moawee"); }

    private WebView page;
    private PermissionRequest waiting;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        byte[] authority;
        try { authority = read("ca.crt"); } catch (IOException none) { authority = new byte[0]; }
        Bridge.start(authority);

        page = new WebView(this);
        page.setBackgroundColor(0xFF16181C);
        WebSettings settings = page.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMediaPlaybackRequiresUserGesture(false);  // speech follows the answer, not a touch
        settings.setTextZoom(100);
        page.addJavascriptInterface(new Bridge(this), "MoaWeeAndroid");
        page.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return serve(request.getUrl().toString());
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !request.getUrl().toString().startsWith(HOME);
            }
        });
        page.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest request) { runOnUiThread(() -> allow(request)); }
        });
        setContentView(page);
        page.loadUrl(HOME + "index.html");
    }

    void tell(String json) { if (page != null) page.evaluateJavascript("MoaWeeAnswer(" + json + ")", null); }

    private WebResourceResponse serve(String address) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Content-Security-Policy", POLICY);
        headers.put("Cache-Control", "no-store");
        String name = address.startsWith(HOME) ? address.substring(HOME.length()) : "";
        try {
            if (!name.matches("[a-z]+\\.(html|css|js|svg)")) throw new IOException("not a file of the page");
            String type = name.endsWith(".html") ? "text/html" : name.endsWith(".css") ? "text/css"
                : name.endsWith(".js") ? "text/javascript" : "image/svg+xml";
            return new WebResourceResponse(type, "utf-8", 200, "OK", headers, new ByteArrayInputStream(read("ui/" + name)));
        } catch (IOException missing) {
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", headers,
                new ByteArrayInputStream(new byte[0]));
        }
    }

    private byte[] read(String name) throws IOException {
        try (InputStream file = getAssets().open(name)) {
            ByteArrayOutputStream whole = new ByteArrayOutputStream();
            byte[] part = new byte[65536];
            for (int n; (n = file.read(part)) > 0; ) whole.write(part, 0, n);
            return whole.toByteArray();
        }
    }

    // --- the microphone, and nothing else

    private void allow(PermissionRequest request) {
        for (String one : request.getResources()) {
            if (!one.equals(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) { request.deny(); return; }
        }
        if (checkSelfPermission(MICROPHONE) == PackageManager.PERMISSION_GRANTED) { grant(request); return; }
        waiting = request;
        requestPermissions(new String[] {MICROPHONE}, 1);
    }

    private static void grant(PermissionRequest request) {
        request.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] answers) {
        PermissionRequest request = waiting;
        waiting = null;
        if (request == null) return;
        if (answers.length > 0 && answers[0] == PackageManager.PERMISSION_GRANTED) grant(request); else request.deny();
    }

    // --- the phone's gestures

    /** Back closes what is open on the page, then puts the app aside without losing the conversation. */
    @Override public void onBackPressed() {
        page.evaluateJavascript("MoaWeeBack()", closed -> { if (!"true".equals(closed)) moveTaskToBack(true); });
    }

    @Override protected void onDestroy() {
        WebView old = page;
        page = null;
        if (old != null) old.destroy();
        super.onDestroy();
    }
}
