package io.github.marcinoktawian.ecookbook

import android.app.Activity
import android.app.AlertDialog
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

// The app is the eCookBook web page in a full-screen WebView: one code base, every change to the
// page shows up here too. What the app adds: an icon, a "Lista zakupów" shortcut, sharing, the
// last loaded pages when the home server can't be reached, and updates of itself from that server.
class MainActivity : Activity() {

    private lateinit var web: WebView
    private var installWhenAllowed = false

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
        if (intent.action == INSTALL_STATUS) onInstallStatus(intent) else checkForUpdate()
    }

    // The "Lista zakupów" shortcut while the app is already open, or the installer reporting back.
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action == INSTALL_STATUS) return onInstallStatus(intent)
        intent.dataString?.let { web.loadUrl(it) }
    }

    override fun onResume() {
        super.onResume()
        web.settings.cacheMode = WebSettings.LOAD_DEFAULT  // back from offline mode: ask the server again
        // Back from the one-time "allow installing apps" screen.
        if (installWhenAllowed && packageManager.canRequestPackageInstalls()) installUpdate()
    }

    // --- Updates: android/publish.sh puts the APK and its versionCode on the home server. --------

    private fun checkForUpdate() = thread {
        val latest = try {
            String(download("app/version.txt")).trim().toLong()
        } catch (e: Exception) {
            return@thread  // away from home or nothing published: try again next start
        }
        val current = packageManager.getPackageInfo(packageName, 0).longVersionCode
        if (latest > current) runOnUiThread {
            if (!isFinishing) AlertDialog.Builder(this)
                .setTitle("Nowa wersja aplikacji")
                .setMessage("Jest nowsza wersja eCookBook. Zainstalować ją teraz?")
                .setPositiveButton("Zainstaluj") { _, _ -> installUpdate() }
                .setNegativeButton("Później", null)
                .show()
        }
    }

    private fun installUpdate() {
        installWhenAllowed = false
        if (!packageManager.canRequestPackageInstalls()) {
            // Once per phone: Android wants the user to let this app install apps.
            installWhenAllowed = true
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
            return
        }
        Toast.makeText(this, "Pobieram nową wersję…", Toast.LENGTH_SHORT).show()
        thread {
            try {
                val apk = download("app/eCookBook.apk")
                val installer = packageManager.packageInstaller
                val id = installer.createSession(PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL))
                installer.openSession(id).use { session ->
                    session.openWrite("eCookBook.apk", 0, apk.size.toLong()).use { it.write(apk); session.fsync(it) }
                    // The installer reports back to this activity (onNewIntent); it fills in the extras.
                    val mutable = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
                    val report = Intent(this, MainActivity::class.java).setAction(INSTALL_STATUS)
                    session.commit(PendingIntent.getActivity(this, 0, report, PendingIntent.FLAG_UPDATE_CURRENT or mutable).intentSender)
                }
            } catch (e: Exception) {
                runOnUiThread { Toast.makeText(this, "Nie udało się pobrać aktualizacji: ${e.message}", Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun onInstallStatus(intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            // Android's own "Update this app?" screen.
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                confirm?.let { startActivity(it) }
            }
            PackageInstaller.STATUS_SUCCESS, PackageInstaller.STATUS_FAILURE_ABORTED -> Unit  // done, or "Cancel" tapped
            else -> Toast.makeText(this, "Aktualizacja się nie udała: ${intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)}", Toast.LENGTH_LONG).show()
        }
    }

    private fun download(path: String): ByteArray {
        val connection = URL(HOME + path).openConnection() as HttpURLConnection
        connection.connectTimeout = 5000
        connection.readTimeout = 30000
        try {
            return connection.inputStream.use { it.readBytes() }
        } finally {
            connection.disconnect()
        }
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
        const val INSTALL_STATUS = "io.github.marcinoktawian.ecookbook.INSTALL_STATUS"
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
