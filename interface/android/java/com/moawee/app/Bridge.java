package com.moawee.app;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.webkit.JavascriptInterface;

/** What the page can ask for (ui/android.js): requests go to the Rust library, answers come back as JSON. */
public final class Bridge {
    private final MainActivity activity;

    Bridge(MainActivity activity) { this.activity = activity; }

    static native void start(byte[] authority);
    private native void run(int id, String command, String request);

    @JavascriptInterface public void call(int id, String command, String request) { run(id, command, request); }

    @JavascriptInterface public void copy(String text) {
        activity.runOnUiThread(() -> ((ClipboardManager) activity.getSystemService("clipboard"))
            .setPrimaryClip(ClipData.newPlainText("MoaWee", text)));
    }

    /** Called by Rust, from its own threads, in the order of the answer's pieces. */
    void answer(String json) { activity.runOnUiThread(() -> activity.tell(json)); }
}
