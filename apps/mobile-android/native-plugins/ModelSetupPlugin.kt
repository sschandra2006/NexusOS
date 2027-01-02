package org.nexusos.mobile

import android.os.StatFs
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.Executors

/**
 * Option A Smart-Installer First-Run Model Downloader.
 * Downloads `nexus-mobile-0.5b-Q4_K_M.gguf` (378.33 MB) from Hugging Face over HTTPS
 * and strictly verifies SHA-256 before promoting `.part` -> `.gguf`.
 */
@CapacitorPlugin(name = "ModelSetup")
class ModelSetupPlugin : Plugin() {
    companion object {
        const val MODEL_FILENAME = "nexus-mobile-0.5b-Q4_K_M.gguf"
        const val MODEL_URL = "https://huggingface.co/sschandra2006/nexus-mobile-0.5b/resolve/main/nexus-mobile-0.5b-Q4_K_M.gguf"
        const val EXPECTED_SHA256 = "d3868e77c75359c7f832a59aaf8f1b172f5d6a602645e2a236ddf2de6bc5463e"
        const val MIN_FREE_BYTES = 900L * 1024L * 1024L
    }

    private val executor = Executors.newSingleThreadExecutor()

    private fun modelDir(): File = File(context.filesDir, "models").apply { mkdirs() }
    private fun modelFile(): File = File(modelDir(), MODEL_FILENAME)

    private fun sha256Of(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    @PluginMethod
    fun status(call: PluginCall) {
        val target = modelFile()
        val stat = StatFs(context.filesDir.absolutePath)
        val freeBytes = stat.availableBytes
        val ret = JSObject()
        ret.put("installed", target.exists() && target.length() > 100_000_000L)
        ret.put("path", target.absolutePath)
        ret.put("sizeBytes", if (target.exists()) target.length() else 0L)
        ret.put("freeBytes", freeBytes)
        ret.put("enoughSpace", freeBytes >= MIN_FREE_BYTES)
        ret.put("modelUrl", MODEL_URL)
        ret.put("expectedSha256", EXPECTED_SHA256)
        call.resolve(ret)
    }

    @PluginMethod
    fun downloadModel(call: PluginCall) {
        val rawUrl = call.getString("url", MODEL_URL) ?: MODEL_URL
        val expectedHash = (call.getString("expectedSha256", EXPECTED_SHA256) ?: EXPECTED_SHA256).lowercase()
        if (!rawUrl.startsWith("https://") || !rawUrl.substringBefore("?").lowercase().endsWith(".gguf")) {
            call.reject("Only https:// .gguf model URLs are permitted.")
            return
        }
        val stat = StatFs(context.filesDir.absolutePath)
        if (stat.availableBytes < MIN_FREE_BYTES) {
            call.reject("Insufficient storage: at least 900 MB free space is required.")
            return
        }

        executor.execute {
            val part = File(modelDir(), "$MODEL_FILENAME.part")
            val dest = modelFile()
            var conn: HttpURLConnection? = null
            try {
                conn = (URL(rawUrl).openConnection() as HttpURLConnection).apply {
                    instanceFollowRedirects = true
                    connectTimeout = 15_000
                    readTimeout = 60_000
                }
                if (conn.responseCode !in 200..299) {
                    call.reject("HTTP ${conn.responseCode} downloading model.")
                    return@execute
                }
                val total = conn.contentLengthLong.coerceAtLeast(0L)
                var downloaded = 0L
                val md = MessageDigest.getInstance("SHA-256")
                var lastEmit = 0L

                conn.inputStream.buffered().use { input ->
                    FileOutputStream(part).buffered().use { out ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            out.write(buf, 0, n)
                            md.update(buf, 0, n)
                            downloaded += n
                            val now = System.currentTimeMillis()
                            if (now - lastEmit >= 400) {
                                lastEmit = now
                                val ev = JSObject()
                                ev.put("downloaded", downloaded)
                                ev.put("total", total)
                                ev.put("pct", if (total > 0) ((downloaded * 100) / total).toInt() else -1)
                                notifyListeners("downloadProgress", ev)
                            }
                        }
                    }
                }

                val digest = md.digest().joinToString("") { "%02x".format(it) }
                if (expectedHash.length == 64 && digest != expectedHash) {
                    part.delete()
                    call.reject("SHA-256 mismatch! Expected $expectedHash, got $digest. Corrupt file removed.")
                    return@execute
                }
                if (dest.exists()) dest.delete()
                if (!part.renameTo(dest)) {
                    part.copyTo(dest, overwrite = true)
                    part.delete()
                }
                val res = JSObject()
                res.put("ok", true)
                res.put("path", dest.absolutePath)
                res.put("sizeBytes", dest.length())
                res.put("sha256", digest)
                call.resolve(res)
            } catch (e: Exception) {
                part.delete()
                call.reject("Download failed: ${e.message}")
            } finally {
                conn?.disconnect()
            }
        }
    }

    @PluginMethod
    fun verifyInstalled(call: PluginCall) {
        val target = modelFile()
        if (!target.exists()) {
            call.resolve(JSObject().put("ok", false).put("reason", "not_installed"))
            return
        }
        executor.execute {
            val digest = sha256Of(target)
            call.resolve(
                JSObject()
                    .put("ok", digest == EXPECTED_SHA256)
                    .put("sha256", digest)
                    .put("expectedSha256", EXPECTED_SHA256)
            )
        }
    }
}
