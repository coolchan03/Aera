package com.aera.app

import android.app.Activity
import android.app.AlertDialog
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.http.SslError
import android.text.InputType
import android.view.View
import android.view.inputmethod.EditorInfo
import android.webkit.SslErrorHandler
import android.webkit.WebResourceError
import android.widget.ScrollView
import java.io.File

/**
 * The whole app: Aera's web interface, so Android has every screen the web version has.
 *
 * Only the server address is remembered. Passwords and sign-in tokens are never stored on the device.
 * Links leading away from that server open in the browser, where the save bridge does not exist.
 */
class FullAppActivity : Activity() {
    private var web: WebView? = null
    private var chooser: ValueCallback<Array<Uri>>? = null
    private var currentUrl: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val url = savedInstanceState?.getString(KEY_URL)
        if (savedInstanceState?.getBoolean(KEY_OPEN, false) == true && url != null) {
            open(url, savedInstanceState)
        } else {
            showAddress()
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        val view = web
        val url = currentUrl
        if (view != null && url != null) {
            outState.putBoolean(KEY_OPEN, true)
            outState.putString(KEY_URL, url)
            view.saveState(outState)
        }
    }

    override fun onPause() {
        web?.onPause()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        web?.onResume()
    }

    override fun onDestroy() {
        web?.destroy()
        web = null
        super.onDestroy()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        val view = web
        if (view != null) {
            view.settings.textZoom = zoomFor(newConfig)
        } else if (currentUrl == null) {
            showAddress()
        }
    }

    private fun zoomFor(config: Configuration): Int =
        (config.fontScale * 100).toInt().coerceIn(50, 300)

    /** Colours from design-system/aera/aera-tokens.json, following the phone's light or dark setting. */
    private class Look(dark: Boolean) {
        val background = Color.parseColor(if (dark) "#0B1220" else "#F5F7FB")
        val surface = Color.parseColor(if (dark) "#121C2E" else "#FFFFFF")
        val text = Color.parseColor(if (dark) "#E8EEF7" else "#182235")
        val muted = Color.parseColor(if (dark) "#AAB8CC" else "#526075")
        val control = Color.parseColor(if (dark) "#607595" else "#7A879B")
        val primary = Color.parseColor(if (dark) "#8CB4FF" else "#1D4ED8")
        val onPrimary = Color.parseColor(if (dark) "#101828" else "#FFFFFF")
        val danger = Color.parseColor(if (dark) "#FFAAA0" else "#B42318")
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private fun box(fill: Int, line: Int) = GradientDrawable().apply {
        setColor(fill)
        setStroke(dp(1), line)
        cornerRadius = dp(4).toFloat()
    }

    private fun showAddress(problem: String = "") {
        web?.destroy()
        web = null
        currentUrl = null
        val night = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        val look = Look(night == Configuration.UI_MODE_NIGHT_YES)
        val prefs = getSharedPreferences("aera", MODE_PRIVATE)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(48), dp(24), dp(24))
        }
        fun add(view: View, top: Int) = column.addView(view, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(top) })
        fun words(value: String, size: Float, colour: Int) = TextView(this).apply {
            text = value
            textSize = size
            setTextColor(colour)
        }
        fun action(value: String, primary: Boolean, run: () -> Unit) = Button(this).apply {
            text = value
            isAllCaps = false
            textSize = 16f
            minHeight = dp(48)
            stateListAnimator = null
            setTextColor(if (primary) look.onPrimary else look.text)
            val shape = if (primary) box(look.primary, look.primary) else box(look.surface, look.control)
            background = RippleDrawable(ColorStateList.valueOf(look.control), shape, null)
            setOnClickListener { run() }
        }
        val error = words(problem, 14f, look.danger).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = if (problem.isEmpty()) View.GONE else View.VISIBLE
        }
        val address = EditText(this).apply {
            id = View.generateViewId()
            setText(prefs.getString("server", ""))
            hint = "https://192.168.1.10:8000"
            textSize = 16f
            minHeight = dp(48)
            setPadding(dp(12), dp(8), dp(12), dp(8))
            setTextColor(look.text)
            setHintTextColor(look.muted)
            background = box(look.surface, look.control)
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_GO
        }
        fun go() {
            val url = address.text.toString().trim().trimEnd('/')
            if ((url.startsWith("http://") || url.startsWith("https://")) && Uri.parse(url).host != null) {
                prefs.edit().putString("server", url).apply()
                open(url)
            } else {
                error.text = "Enter the full address, starting with https:// or http://"
                error.visibility = View.VISIBLE
                address.requestFocus()
            }
        }
        address.setOnEditorActionListener { _, _, _ -> go(); true }
        add(words("Aera", 28f, look.text).apply { setTypeface(typeface, Typeface.BOLD) }, 0)
        add(words("Start the Aera web server on your computer, then enter its address here. Use https unless the " +
            "server is on this device. If the connection drops, the page keeps journal entries on this device " +
            "until you send them.", 16f, look.muted), 8)
        add(words("Server address", 14f, look.muted).apply { labelFor = address.id }, 24)
        add(address, 4)
        add(error, 8)
        add(action("Open Aera", true) { go() }, 16)
        add(action("Classic screens", false) { startActivity(Intent(this, MainActivity::class.java)) }, 12)
        setContentView(ScrollView(this).apply {
            setBackgroundColor(look.background)
            isFillViewport = true
            fitsSystemWindows = true
            addView(column)
        })
    }

    private fun open(url: String, restored: Bundle? = null) {
        val server = Uri.parse(url)
        currentUrl = url
        val view = WebView(this)
        view.settings.javaScriptEnabled = true
        view.settings.domStorageEnabled = true // offline journal queue and theme
        view.settings.allowFileAccess = false
        view.settings.allowContentAccess = false
        view.settings.allowFileAccessFromFileURLs = false
        view.settings.allowUniversalAccessFromFileURLs = false
        view.settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        view.settings.textZoom = zoomFor(resources.configuration) // follow the device font size
        view.addJavascriptInterface(Saver(), "AeraAndroid")
        view.webViewClient = object : WebViewClient() {
            override fun onRenderProcessGone(v: WebView, detail: RenderProcessGoneDetail): Boolean {
                showAddress("The Aera page stopped unexpectedly. Open it again; entries already saved are on the server.")
                return true
            }

            override fun shouldOverrideUrlLoading(v: WebView, request: WebResourceRequest): Boolean {
                val to = request.url
                if (to.scheme == server.scheme && to.authority == server.authority) return false
                startActivity(Intent(Intent.ACTION_VIEW, to))
                return true
            }

            override fun onReceivedError(v: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) {
                    v.post { showAddress("Could not reach $url. Check that the server is running and the address is right.") }
                }
            }

            override fun onReceivedSslError(v: WebView, handler: SslErrorHandler, error: SslError) {
                handler.cancel()
                v.post { showAddress("This device does not trust the certificate at $url, so nothing was sent.") }
            }
        }
        view.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(v: WebView, callback: ValueCallback<Array<Uri>>,
                                           params: FileChooserParams): Boolean {
                chooser?.onReceiveValue(null)
                chooser = callback
                startActivityForResult(params.createIntent(), PICK)
                return true
            }
        }
        web = view
        if (restored == null || view.restoreState(restored) == null) {
            view.loadUrl(url)
        }
        setContentView(view)
    }

    /** Called by the page to keep an exported file. */
    private inner class Saver {
        @JavascriptInterface
        fun save(name: String, base64: String) {
            val safe = name.replace(Regex("[^A-Za-z0-9._ -]"), "_").trimStart('.').ifEmpty { "aera-export" }
            val message = try {
                val data = Base64.decode(base64, Base64.DEFAULT)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    val values = ContentValues().apply { put(MediaStore.Downloads.DISPLAY_NAME, safe) }
                    val target = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                        ?: error("no place to save")
                    contentResolver.openOutputStream(target)!!.use { it.write(data) }
                    "Saved $safe to Downloads"
                } else {
                    val folder = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)!!
                    File(folder, safe).writeBytes(data)
                    "Saved ${File(folder, safe).absolutePath}"
                }
            } catch (error: Exception) {
                "Could not save $safe: ${error.message}"
            }
            runOnUiThread { Toast.makeText(this@FullAppActivity, message, Toast.LENGTH_LONG).show() }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == PICK) {
            chooser?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            chooser = null
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web == null) {
            super.onBackPressed()
            return
        }
        if (web?.canGoBack() == true) {
            web?.goBack()
            return
        }
        AlertDialog.Builder(this)
            .setMessage("Leave this company? You will need to sign in again.")
            .setPositiveButton("Leave") { _, _ -> showAddress() }
            .setNegativeButton("Stay", null)
            .show()
    }

    private companion object {
        const val PICK = 1
        const val KEY_URL = "aera-server-url"
        const val KEY_OPEN = "aera-page-open"
    }
}
