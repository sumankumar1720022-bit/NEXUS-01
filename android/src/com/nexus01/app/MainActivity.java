package com.nexus01.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

/**
 * NEXUS-01 Android WebView client.
 *
 * Connects to a running NEXUS-01 backend (default: http://127.0.0.1:8000/ui for
 * Termux on the same phone, or any LAN/HTTPS URL configured via the Server button).
 */
public class MainActivity extends Activity {
    private static final String PREFS_NAME = "nexus01_prefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String DEFAULT_URL = "http://127.0.0.1:8000/ui";

    private WebView webView;
    private ProgressBar progressBar;
    private TextView hostLabel;
    private SharedPreferences prefs;
    private String currentUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        getWindow().setStatusBarColor(Color.parseColor("#0A121E"));
        getWindow().setNavigationBarColor(Color.parseColor("#070D16"));

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        currentUrl = sanitizeUrl(prefs.getString(KEY_SERVER_URL, DEFAULT_URL));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#070D16"));

        // Compact native toolbar for Server URL switching & Reload
        LinearLayout toolbar = new LinearLayout(this);
        toolbar.setOrientation(LinearLayout.HORIZONTAL);
        toolbar.setBackgroundColor(Color.parseColor("#0A121E"));
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        int padH = dp(12);
        int padV = dp(6);
        toolbar.setPadding(padH, padV, padH, padV);

        TextView brand = new TextView(this);
        brand.setText("N1");
        brand.setTextColor(Color.parseColor("#38BDF8"));
        brand.setTextSize(15f);
        brand.setPadding(0, 0, dp(8), 0);
        toolbar.addView(brand);

        hostLabel = new TextView(this);
        hostLabel.setText(displayHost(currentUrl));
        hostLabel.setTextColor(Color.parseColor("#94A3B8"));
        hostLabel.setTextSize(12f);
        LinearLayout.LayoutParams hostParams = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.0f);
        hostLabel.setLayoutParams(hostParams);
        hostLabel.setSingleLine(true);
        toolbar.addView(hostLabel);

        Button serverBtn = makeToolbarButton("Server");
        serverBtn.setOnClickListener(v -> showServerUrlDialog());
        toolbar.addView(serverBtn);

        Button reloadBtn = makeToolbarButton("Reload");
        LinearLayout.LayoutParams reloadParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(32));
        reloadParams.leftMargin = dp(6);
        reloadBtn.setLayoutParams(reloadParams);
        reloadBtn.setOnClickListener(v -> loadTargetUrl());
        toolbar.addView(reloadBtn);

        root.addView(toolbar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(ProgressBar.GONE);
        root.addView(progressBar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#070D16"));
        configureWebView(webView);
        root.addView(webView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1.0f));

        setContentView(root);
        loadTargetUrl();
    }

    private Button makeToolbarButton(String label) {
        Button btn = new Button(this);
        btn.setText(label);
        btn.setAllCaps(false);
        btn.setTextColor(Color.parseColor("#E2E8F0"));
        btn.setTextSize(11.5f);
        btn.setBackgroundColor(Color.parseColor("#162336"));
        btn.setPadding(dp(10), dp(2), dp(10), dp(2));
        btn.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(32)));
        return btn;
    }

    private void configureWebView(WebView wv) {
        WebSettings settings = wv.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);

        wv.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress < 100) {
                    progressBar.setVisibility(ProgressBar.VISIBLE);
                    progressBar.setProgress(newProgress);
                } else {
                    progressBar.setVisibility(ProgressBar.GONE);
                }
            }

            @Override
            public boolean onConsoleMessage(ConsoleMessage consoleMessage) {
                return super.onConsoleMessage(consoleMessage);
            }
        });

        wv.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null) return false;
                String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
                if ("http".equals(scheme) || "https".equals(scheme)) {
                    String targetHost = displayHost(currentUrl);
                    String reqHost = uri.getHost() == null ? "" : uri.getHost();
                    if (targetHost.startsWith(reqHost) || reqHost.equals("127.0.0.1") || reqHost.equals("localhost")) {
                        return false;
                    }
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    showOfflinePage(error != null && error.getDescription() != null
                            ? error.getDescription().toString()
                            : "Unable to reach NEXUS-01 server");
                }
            }
        });
    }

    private void loadTargetUrl() {
        hostLabel.setText(displayHost(currentUrl));
        webView.loadUrl(currentUrl);
    }

    private void showOfflinePage(String errorText) {
        String safeUrl = escapeHtml(currentUrl);
        String safeErr = escapeHtml(errorText);
        String html = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;padding:28px 20px;background:#070d16;color:#e2e8f0;font-family:sans-serif;}"
                + ".card{max-width:440px;margin:24px auto;background:#0f172a;border:1px solid #1e293b;border-radius:14px;padding:22px;}"
                + "h1{font-size:20px;margin:0 0 8px;color:#38bdf8;}p{font-size:14px;line-height:1.5;color:#cbd5e1;}"
                + "code{background:#1e293b;padding:2px 6px;border-radius:5px;color:#7dd3fc;font-size:12.5px;}"
                + "a.btn{display:inline-block;margin-top:14px;background:#0284c7;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600;}</style></head>"
                + "<body><div class='card'><h1>NEXUS-01 Server Offline</h1>"
                + "<p>Could not connect to <code>" + safeUrl + "</code><br><small style='color:#f87171'>" + safeErr + "</small></p>"
                + "<p><b>Termux mein start karne ke liye:</b><br>1. Open Termux<br>2. <code>cd NEXUS-01 && python run.py</code><br>3. Wapas aakar Retry dabayein.</p>"
                + "<p>Agar server kisi dusre PC/LAN par chal raha hai to upar <b>Server</b> button dabakar uska URL dalein.</p>"
                + "<a class='btn' href='" + safeUrl + "'>Retry Connection</a></div></body></html>";
        webView.loadDataWithBaseURL(currentUrl, html, "text/html", "UTF-8", null);
    }

    private void showServerUrlDialog() {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl);
        input.setSelection(input.getText().length());
        input.setTextColor(Color.WHITE);
        input.setHint("http://127.0.0.1:8000/ui");

        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(dp(20), dp(12), dp(20), dp(4));
        wrap.addView(input);

        new AlertDialog.Builder(this)
                .setTitle("NEXUS-01 Server URL")
                .setMessage("Enter Termux localhost (http://127.0.0.1:8000/ui) or your LAN/HTTPS server URL:")
                .setView(wrap)
                .setPositiveButton("Connect", (dialog, which) -> {
                    String entered = sanitizeUrl(input.getText().toString());
                    currentUrl = entered;
                    prefs.edit().putString(KEY_SERVER_URL, currentUrl).apply();
                    Toast.makeText(this, "Connecting to " + currentUrl, Toast.LENGTH_SHORT).show();
                    loadTargetUrl();
                })
                .setNeutralButton("Reset Default", (dialog, which) -> {
                    currentUrl = DEFAULT_URL;
                    prefs.edit().putString(KEY_SERVER_URL, currentUrl).apply();
                    loadTargetUrl();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private String sanitizeUrl(String raw) {
        if (raw == null) return DEFAULT_URL;
        String u = raw.trim();
        if (u.isEmpty()) return DEFAULT_URL;
        if (!u.startsWith("http://") && !u.startsWith("https://")) {
            u = "http://" + u;
        }
        return u;
    }

    private String displayHost(String url) {
        try {
            Uri uri = Uri.parse(url);
            String host = uri.getHost();
            int port = uri.getPort();
            if (host == null || host.isEmpty()) return url;
            return port > 0 ? host + ":" + port : host;
        } catch (Exception e) {
            return url;
        }
    }

    private String escapeHtml(String text) {
        if (text == null) return "";
        return text.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\"", "&quot;")
                .replace("'", "&#39;");
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.destroy();
        }
        super.onDestroy();
    }
}
