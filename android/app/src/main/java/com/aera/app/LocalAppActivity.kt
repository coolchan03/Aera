package com.aera.app

import android.app.Activity
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import java.io.ByteArrayInputStream
import java.io.File
import java.io.IOException

/**
 * Aera on the phone itself: the browser edition and its Python runtime are inside the app (assets/site),
 * so no server, address or network is needed. The open company is kept in the app's own storage.
 */
class LocalAppActivity : Activity() {
    private var web: WebView? = null
    private var chooser: ValueCallback<Array<Uri>>? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        start()
    }

    private fun start() {
        val view = WebView(this)
        view.fitsSystemWindows = true
        view.settings.javaScriptEnabled = true
        view.settings.domStorageEnabled = true
        view.settings.allowFileAccess = false
        view.settings.allowContentAccess = false
        view.settings.textZoom = (resources.configuration.fontScale * 100).toInt().coerceIn(50, 300)
        view.addJavascriptInterface(Bridge(), "AeraAndroid")
        view.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(v: WebView, request: WebResourceRequest): WebResourceResponse? =
                if (request.url.host == HOST) asset(request.url.path ?: "/") else null

            override fun shouldOverrideUrlLoading(v: WebView, request: WebResourceRequest): Boolean {
                if (request.url.host == HOST) return false
                startActivity(Intent(Intent.ACTION_VIEW, request.url))
                return true
            }

            override fun onRenderProcessGone(v: WebView, detail: RenderProcessGoneDetail): Boolean {
                Toast.makeText(this@LocalAppActivity, "Aera restarted. Your last change is kept.", Toast.LENGTH_LONG).show()
                web = null
                v.destroy()
                start()
                return true
            }
        }
        view.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(v: WebView, callback: ValueCallback<Array<Uri>>,
                                           params: FileChooserParams): Boolean {
                chooser?.onReceiveValue(null)
                chooser = callback
                // Android does not know the .aera type, so offer every file and let Aera check it.
                val pick = Intent(Intent.ACTION_GET_CONTENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE)
                startActivityForResult(pick, PICK)
                return true
            }
        }
        web = view
        setContentView(view)
        view.loadUrl("https://$HOST/index.html")
    }

    private fun asset(path: String): WebResourceResponse {
        val name = path.trimStart('/').ifEmpty { "index.html" }
        val type = when (name.substringAfterLast('.')) {
            "html" -> "text/html"
            "js" -> "text/javascript"
            "json" -> "application/json"
            "wasm" -> "application/wasm"
            else -> "application/octet-stream"
        }
        return try {
            if (name.contains("..")) throw IOException("refused")
            WebResourceResponse(type, "utf-8", assets.open("site/$name"))
        } catch (error: IOException) {
            WebResourceResponse("text/plain", "utf-8", 404, "Not found", emptyMap(), ByteArrayInputStream(ByteArray(0)))
        }
    }

    override fun onPause() {
        web?.evaluateJavascript("window.aeraFlush && window.aeraFlush()", null)
        super.onPause()
    }

    override fun onDestroy() {
        web?.destroy()
        web = null
        super.onDestroy()
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == PICK) {
            chooser?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            chooser = null
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        moveTaskToBack(true) // keep the open company, and any sign-in, as they are
    }

    /** What the page can ask of the phone: keep a file, or connect to Aera on a computer instead. */
    private inner class Bridge {
        @JavascriptInterface
        fun save(name: String, base64: String): Boolean {
            val safe = name.replace(Regex("[^A-Za-z0-9._ -]"), "_").trimStart('.').ifEmpty { "aera-export" }
            var saved = false
            val message = try {
                val data = Base64.decode(base64, Base64.DEFAULT)
                val where = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    val values = ContentValues().apply { put(MediaStore.Downloads.DISPLAY_NAME, safe) }
                    val target = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                        ?: error("no place to save")
                    contentResolver.openOutputStream(target)!!.use { it.write(data) }
                    "Downloads"
                } else {
                    val folder = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)!!
                    File(folder, safe).writeBytes(data)
                    folder.absolutePath
                }
                saved = true
                "Saved $safe to $where"
            } catch (error: Exception) {
                "Could not save $safe: ${error.message}"
            }
            runOnUiThread { Toast.makeText(this@LocalAppActivity, message, Toast.LENGTH_LONG).show() }
            return saved
        }

        @JavascriptInterface
        fun connect() {
            runOnUiThread { startActivity(Intent(this@LocalAppActivity, FullAppActivity::class.java)) }
        }
    }

    private companion object {
        const val PICK = 1
        const val HOST = "appassets.androidplatform.net" // reserved by Android for an app's own files
    }
}
