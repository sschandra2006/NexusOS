package org.nexusos.mobile

import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Lightweight 3-Tier Zero-MCP Public Web Fetcher & Crawler for Android.
 * Tier 1: Static HTTPS fetch + HTML text extractor (tiny RAM, 200-600 ms).
 * Tier 2: Sandboxed headless OS WebView (0 MB APK overhead, cookies/storage/files OFF,
 *         destroyed right after extracting text) for JS-heavy public docs.
 * Strict SSRF guard: https:// public hosts only, rejects loopback/RFC1918/link-local IPs,
 * caps at 3 pages / 1-hop, wraps output in `<untrusted_data>`.
 */
@CapacitorPlugin(name = "WebCrawler")
class WebCrawlerPlugin : Plugin() {
    companion object {
        const val MAX_PAGES = 3
        const val MAX_CHARS_PER_PAGE = 900
        private val TAG_STRIP_RE = Regex("<(script|style|noscript|svg|header|footer|nav)[\\s\\S]*?</\\1>", RegexOption.IGNORE_CASE)
        private val ANY_TAG_RE = Regex("<[^>]+>")
        private val WS_RE = Regex("\\s+")
        private val DDG_LINK_RE = Regex("class=\"result__a\"[^>]*href=\"([^\"]+)\"[^>]*>([\\s\\S]*?)</a>", RegexOption.IGNORE_CASE)
    }

    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    private fun isPublicHttpsUrl(rawUrl: String): Boolean {
        return try {
            val u = URL(rawUrl)
            if (!u.protocol.equals("https", ignoreCase = true)) return false
            val host = (u.host ?: "").lowercase()
            if (host.isEmpty() || host == "localhost" || host == "metadata.google.internal") return false
            val addrs = InetAddress.getAllByName(host)
            if (addrs.isEmpty()) return false
            for (ip in addrs) {
                if (ip.isLoopbackAddress || ip.isSiteLocalAddress || ip.isLinkLocalAddress ||
                    ip.isMulticastAddress || ip.isAnyLocalAddress
                ) return false
            }
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun htmlToCleanText(html: String): String {
        val noNoise = TAG_STRIP_RE.replace(html, " ")
        val plain = ANY_TAG_RE.replace(noNoise, " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", "\"")
            .replace("&#39;", "'")
            .replace("&nbsp;", " ")
        return WS_RE.replace(plain, " ").trim()
    }

    private fun fetchStatic(url: String): String {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            instanceFollowRedirects = false // Re-validate redirect safety manually
            connectTimeout = 7_000
            readTimeout = 8_000
            setRequestProperty("User-Agent", "NexusMobile-StudyBot/1.1 (read-only)")
        }
        return try {
            val code = conn.responseCode
            if (code in 301..308) {
                val loc = conn.getHeaderField("Location") ?: ""
                if (loc.startsWith("https://") && isPublicHttpsUrl(loc)) fetchStatic(loc) else ""
            } else if (code in 200..299) {
                val raw = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText().take(80_000) }
                htmlToCleanText(raw)
            } else ""
        } finally {
            conn.disconnect()
        }
    }

    private fun fetchWithSandboxedWebView(url: String): String {
        var result = ""
        val latch = CountDownLatch(1)
        mainHandler.post {
            val wv = WebView(context)
            try {
                CookieManager.getInstance().setAcceptCookie(false)
                wv.settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = false
                    databaseEnabled = false
                    allowFileAccess = false
                    allowContentAccess = false
                    mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                    blockNetworkImage = true
                    cacheMode = WebSettings.LOAD_NO_CACHE
                }
                wv.webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                        return !isPublicHttpsUrl(request.url.toString())
                    }
                    override fun onPageFinished(view: WebView, finishedUrl: String) {
                        view.evaluateJavascript("(document.body && document.body.innerText) ? document.body.innerText.slice(0, 4000) : ''") { value ->
                            result = (value ?: "")
                                .trim()
                                .removeSurrounding("\"")
                                .replace("\\n", " ")
                                .replace("\\t", " ")
                                .replace("\\\"", "\"")
                            view.destroy()
                            latch.countDown()
                        }
                    }
                }
                wv.loadUrl(url)
                mainHandler.postDelayed({
                    if (latch.count > 0) {
                        try { wv.stopLoading(); wv.destroy() } catch (_: Exception) {}
                        latch.countDown()
                    }
                }, 9_000L)
            } catch (_: Exception) {
                try { wv.destroy() } catch (_: Exception) {}
                latch.countDown()
            }
        }
        latch.await(11, TimeUnit.SECONDS)
        return WS_RE.replace(result, " ").trim()
    }

    @PluginMethod
    fun searchAndCrawl(call: PluginCall) {
        val query = (call.getString("query", "") ?: "").trim()
        val maxPages = (call.getInt("maxPages", MAX_PAGES) ?: MAX_PAGES).coerceIn(1, MAX_PAGES)
        if (query.isEmpty()) {
            call.reject("query required")
            return
        }
        executor.execute {
            try {
                val encQ = URLEncoder.encode(query, "UTF-8")
                val searchUrl = "https://html.duckduckgo.com/html/?q=$encQ"
                val conn = (URL(searchUrl).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 8_000
                    readTimeout = 9_000
                    setRequestProperty("User-Agent", "NexusMobile-StudyBot/1.1 (read-only)")
                }
                val html = try {
                    if (conn.responseCode in 200..299) {
                        conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText().take(120_000) }
                    } else ""
                } finally {
                    conn.disconnect()
                }

                val urls = mutableListOf<Pair<String, String>>()
                for (m in DDG_LINK_RE.findAll(html)) {
                    var href = m.groupValues[1]
                    if (href.contains("uddg=")) {
                        val encTarget = href.substringAfter("uddg=").substringBefore("&")
                        href = java.net.URLDecoder.decode(encTarget, "UTF-8")
                    }
                    val title = htmlToCleanText(m.groupValues[2]).take(100)
                    if (href.startsWith("https://") && isPublicHttpsUrl(href)) {
                        urls.add(href to title)
                    }
                    if (urls.size >= maxPages) break
                }

                val out = JSArray()
                for ((u, title) in urls) {
                    var text = fetchStatic(u)
                    var engine = "okhttp_static"
                    if (text.length < 150) {
                        text = fetchWithSandboxedWebView(u)
                        engine = "sandboxed_webview"
                    }
                    if (text.isEmpty()) continue
                    val host = try { URL(u).host } catch (_: Exception) { "web" }
                    val snippet = text.take(MAX_CHARS_PER_PAGE)
                    out.put(
                        JSObject()
                            .put("title", title.ifEmpty { host })
                            .put("url", u)
                            .put("domain", host)
                            .put("engine", engine)
                            .put("snippet", snippet)
                            .put("untrustedContent", "<untrusted_data source=\"$u\">\n$snippet\n</untrusted_data>")
                    )
                }

                call.resolve(
                    JSObject()
                        .put("ok", true)
                        .put("mode", "android_zero_mcp_crawler")
                        .put("count", out.length())
                        .put("results", out)
                )
            } catch (e: Exception) {
                call.reject("Web crawl error: ${e.message}")
            }
        }
    }

    @PluginMethod
    fun fetchUrl(call: PluginCall) {
        val rawUrl = (call.getString("url", "") ?: "").trim()
        if (!isPublicHttpsUrl(rawUrl)) {
            call.reject("Only public https:// URLs are allowed.")
            return
        }
        executor.execute {
            var text = fetchStatic(rawUrl)
            var engine = "okhttp_static"
            if (text.length < 150) {
                text = fetchWithSandboxedWebView(rawUrl)
                engine = "sandboxed_webview"
            }
            val snippet = text.take(2400)
            call.resolve(
                JSObject()
                    .put("ok", snippet.isNotEmpty())
                    .put("url", rawUrl)
                    .put("engine", engine)
                    .put("snippet", snippet)
                    .put("untrustedContent", "<untrusted_data source=\"$rawUrl\">\n$snippet\n</untrusted_data>")
            )
        }
    }
}
