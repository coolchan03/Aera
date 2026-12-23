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
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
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

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        showAddress()
    }

    private fun showAddress() {
        web?.destroy()
        web = null
        val prefs = getSharedPreferences("aera", MODE_PRIVATE)
        val address = EditText(this).apply {
            hint = "Server address, for example https://192.168.1.10:8000"
            setText(prefs.getString("server", "http://10.0.2.2:8000"))
            contentDescription = "Server address"
        }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 96, 48, 48)
        }
        layout.addView(TextView(this).apply { text = "Aera"; textSize = 28f })
        layout.addView(TextView(this).apply {
            text = "Run the Aera web server on your computer, then enter its address. " +
                "Use https for anything but your own device or emulator."
        })
        layout.addView(address)
        layout.addView(Button(this).apply {
            text = "Open"
            setOnClickListener {
                val url = address.text.toString().trim().trimEnd('/')
                if (url.startsWith("http://") || url.startsWith("https://")) {
                    prefs.edit().putString("server", url).apply()
                    open(url)
                } else {
                    Toast.makeText(context, "The address starts with http:// or https://", Toast.LENGTH_LONG).show()
                }
            }
        })
        layout.addView(Button(this).apply {
            text = "Classic screens"
            setOnClickListener { startActivity(Intent(context, MainActivity::class.java)) }
        })
        setContentView(layout)
    }

    private fun open(url: String) {
        val server = Uri.parse(url)
        val view = WebView(this)
        view.settings.javaScriptEnabled = true
        view.settings.domStorageEnabled = true // offline journal queue and theme
        view.settings.allowFileAccess = false
        view.settings.allowContentAccess = false
        view.addJavascriptInterface(Saver(), "AeraAndroid")
        view.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, request: WebResourceRequest): Boolean {
                val to = request.url
                if (to.scheme == server.scheme && to.authority == server.authority) return false
                startActivity(Intent(Intent.ACTION_VIEW, to))
                return true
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
        view.loadUrl(url)
        web = view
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
        AlertDialog.Builder(this)
            .setMessage("Leave this company? You will need to sign in again.")
            .setPositiveButton("Leave") { _, _ -> showAddress() }
            .setNegativeButton("Stay", null)
            .show()
    }

    private companion object {
        const val PICK = 1
    }
}
