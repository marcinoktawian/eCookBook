package io.github.marcinoktawian.ecookbook

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient

// The app is the eCookBook web page in a full-screen WebView: one code base, every change to the
// page shows up here too. What the app adds: an icon, a "Lista zakupów" shortcut, sharing the
// shopping list, and the last loaded pages when the home server can't be reached.
class MainActivity : Activity() {

    private lateinit var web: WebView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        setContentView(web)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true  // the shopping list lives in localStorage
        web.addJavascriptInterface(Bridge(), "ecookbookApp")
        web.webViewClient = Client()
        // Without a chrome client WebView drops confirm()/alert(): "Wyczyść" and "Usuń" got an instant
        // "Cancel". The default one shows them as ordinary Android dialogs.
        web.webChromeClient = WebChromeClient()
        if (savedInstanceState != null) web.restoreState(savedInstanceState) else web.loadUrl(intent.dataString ?: HOME)
    }

    // The "Lista zakupów" shortcut while the app is already open.
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        intent.dataString?.let { web.loadUrl(it) }
    }

    // Back from offline mode: ask the server again from now on.
    override fun onResume() {
        super.onResume()
        web.settings.cacheMode = WebSettings.LOAD_DEFAULT
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    @Deprecated("Fine with targetSdk 34, which has no predictive back")
    override fun onBackPressed() {
        if (web.canGoBack()) web.goBack() else super.onBackPressed()
    }

    private inner class Client : WebViewClient() {
        // Links to other sites (e.g. a recipe's YouTube source) open in their own app.
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (request.url.host == HOST) return false
            startActivity(Intent(Intent.ACTION_VIEW, request.url))
            return true
        }

        // No server (away from home, Wi-Fi off): show the cached pages; with nothing cached, say so
        // in plain words instead of the WebView's error page.
        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!request.isForMainFrame) return
            if (view.settings.cacheMode != WebSettings.LOAD_CACHE_ELSE_NETWORK) {
                view.settings.cacheMode = WebSettings.LOAD_CACHE_ELSE_NETWORK
                view.reload()
            } else {
                view.loadDataWithBaseURL(null, OFFLINE_PAGE, "text/html", "utf-8", null)
            }
        }
    }

    // Called from the page as window.ecookbookApp.*; runs off the UI thread.
    private inner class Bridge {
        @JavascriptInterface
        fun share(text: String) = runOnUiThread {
            val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text)
            startActivity(Intent.createChooser(send, "Udostępnij"))
        }

        @JavascriptInterface
        fun retry() = runOnUiThread {
            web.settings.cacheMode = WebSettings.LOAD_DEFAULT
            web.loadUrl(HOME)
        }
    }

    companion object {
        const val HOST = "ecookbook.pi-nas.lan"
        const val HOME = "http://$HOST/"
        val OFFLINE_PAGE = """
            <!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
            <body style="font:18px/1.5 sans-serif;padding:32px;color:#1d1b18;background:#faf8f4">
            <h2>Nie widzę domowego serwera</h2>
            <p>Połącz się z domowym Wi-Fi i spróbuj jeszcze raz.</p>
            <button onclick="ecookbookApp.retry()" style="font:inherit;padding:12px 20px;border:0;
              border-radius:10px;background:#2f6b4f;color:#fff">Spróbuj ponownie</button>
        """.trimIndent()
    }
}
