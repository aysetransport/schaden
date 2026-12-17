package de.aysetransport.zigaretten;

import android.Manifest;
import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore;
import android.webkit.ValueCallback;
import android.webkit.GeolocationPermissions;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

public class MainActivity extends Activity {
    // Die Seite kommt aus dem Netz, damit neue Automaten und Änderungen ohne App-Update ankommen.
    // Ohne Netz zeigt die App die mitgelieferte Fassung.
    private static final String SEITE = "https://aysetransport.github.io/schaden/zigaretten/";
    private static final String HOST = "aysetransport.github.io";
    private static final String OFFLINE = "file:///android_asset/index.html";
    private static final int ORT_ANFRAGE = 1;
    private static final int FOTO_ANFRAGE = 2;

    private WebView web;
    private GeolocationPermissions.Callback wartet;
    private String wartetOrigin;
    private ValueCallback<Uri[]> fotoRueckruf;
    private Uri kameraBild;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        setContentView(web);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setGeolocationEnabled(true);
        s.setAllowFileAccess(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (HOST.equals(u.getHost()) && u.getPath() != null && u.getPath().startsWith("/schaden/zigaretten")) return false;
                // Routen und Karten-Links in Google Maps bzw. im Browser öffnen
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame() && !OFFLINE.equals(v.getUrl())) v.loadUrl(OFFLINE);
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback cb) {
                if (hatOrt()) { cb.invoke(origin, true, false); return; }
                wartet = cb;
                wartetOrigin = origin;
                requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION}, ORT_ANFRAGE);
            }

            // Foto für eine Meldung: Kamera oder Galerie
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (fotoRueckruf != null) fotoRueckruf.onReceiveValue(null);
                fotoRueckruf = cb;
                kameraBild = null;
                Intent galerie = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("image/*");
                Intent wahl = Intent.createChooser(galerie, "Foto des Automaten");
                // Kamera mit voller Auflösung über die Mediathek, dafür braucht es ab Android 10 keine Speicherberechtigung
                if (Build.VERSION.SDK_INT >= 29) {
                    try {
                        ContentValues cv = new ContentValues();
                        cv.put(MediaStore.Images.Media.DISPLAY_NAME, "automat-" + System.currentTimeMillis() + ".jpg");
                        cv.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
                        kameraBild = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cv);
                        Intent kamera = new Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, kameraBild)
                            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                        wahl.putExtra(Intent.EXTRA_INITIAL_INTENTS, new Intent[]{kamera});
                    } catch (Exception e) { kameraBild = null; }
                }
                try { startActivityForResult(wahl, FOTO_ANFRAGE); }
                catch (Exception e) { fotoRueckruf = null; cb.onReceiveValue(null); return false; }
                return true;
            }
        });

        if (state != null) web.restoreState(state); else web.loadUrl(SEITE);
    }

    private boolean hatOrt() {
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
            || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        if (code == ORT_ANFRAGE && wartet != null) {
            wartet.invoke(wartetOrigin, hatOrt(), false);
            wartet = null;
        }
    }

    @Override
    protected void onActivityResult(int code, int res, Intent data) {
        if (code != FOTO_ANFRAGE || fotoRueckruf == null) { super.onActivityResult(code, res, data); return; }
        Uri[] ergebnis = null;
        if (res == RESULT_OK) {
            if (data != null && data.getData() != null) ergebnis = new Uri[]{data.getData()};
            else if (kameraBild != null) ergebnis = new Uri[]{kameraBild};
        } else if (kameraBild != null) {
            // Abgebrochen: leeren Eintrag in der Mediathek wieder entfernen
            try { getContentResolver().delete(kameraBild, null, null); } catch (Exception ignored) { }
        }
        fotoRueckruf.onReceiveValue(ergebnis);
        fotoRueckruf = null;
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack(); else super.onBackPressed();
    }
}
