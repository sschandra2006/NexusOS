package org.nexusos.mobile

import android.database.sqlite.SQLiteDatabase
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.io.File
import java.io.FileOutputStream

/**
 * Zero-MCP Offline SQLite FTS5 (BM25) Corpus Plugin.
 * Copies bundled `assets/cyber_corpus_lite.db` (DELETE journal, single file) on first launch
 * and applies the same 1.25x soft category boost as desktop `cyber_corpus.py`.
 */
@CapacitorPlugin(name = "FtsCorpus")
class FtsCorpusPlugin : Plugin() {
    companion object {
        const val DB_NAME = "cyber_corpus_lite.db"
        private val TOKEN_RE = Regex("[a-zA-Z0-9_\\-\\.\\+/]{2,}")
    }

    private fun ensureDbFile(): File {
        val out = File(context.filesDir, DB_NAME)
        if (!out.exists() || out.length() < 10_000L) {
            context.assets.open(DB_NAME).use { input ->
                FileOutputStream(out).use { output -> input.copyTo(output) }
            }
        }
        return out
    }

    private fun buildSafeFtsQuery(raw: String): String {
        val seen = LinkedHashSet<String>()
        for (m in TOKEN_RE.findAll(raw)) {
            val tok = m.value.replace("\"", "")
            if (tok.isNotEmpty()) seen.add("\"$tok\"*")
            if (seen.size >= 12) break
        }
        return seen.joinToString(" OR ")
    }

    @PluginMethod
    fun search(call: PluginCall) {
        val query = (call.getString("query", "") ?: "").trim()
        val category = (call.getString("category", "") ?: "").trim().lowercase()
        val limit = (call.getInt("limit", 6) ?: 6).coerceIn(1, 20)
        val ftsQ = buildSafeFtsQuery(query)

        try {
            val dbFile = ensureDbFile()
            SQLiteDatabase.openDatabase(dbFile.absolutePath, null, SQLiteDatabase.OPEN_READONLY).use { db ->
                val rows = mutableListOf<Pair<Double, JSObject>>()
                if (ftsQ.isEmpty()) {
                    val sql = if (category.isNotEmpty() && category != "all") {
                        "SELECT id,title,category,source,citation,content FROM entries WHERE category=? ORDER BY title LIMIT ?"
                    } else {
                        "SELECT id,title,category,source,citation,content FROM entries ORDER BY title LIMIT ?"
                    }
                    val args = if (category.isNotEmpty() && category != "all") {
                        arrayOf(category, limit.toString())
                    } else {
                        arrayOf(limit.toString())
                    }
                    db.rawQuery(sql, args).use { cur ->
                        while (cur.moveToNext()) {
                            rows.add(0.0 to rowObj(cur.getString(0), cur.getString(1), cur.getString(2), cur.getString(3), cur.getString(4), cur.getString(5), 0.0))
                        }
                    }
                } else {
                    val pool = maxOf(limit * 4, 20)
                    val sql = """
                        SELECT e.id,e.title,e.category,e.source,e.citation,e.content,
                               bm25(entries_fts, 0.0, 5.0, 1.5, 1.0, 2.5, 3.0, 1.0) AS rank_score
                        FROM entries_fts
                        JOIN entries e ON e.id = entries_fts.id
                        WHERE entries_fts MATCH ?
                        ORDER BY rank_score ASC
                        LIMIT ?
                    """.trimIndent()
                    db.rawQuery(sql, arrayOf(ftsQ, pool.toString())).use { cur ->
                        while (cur.moveToNext()) {
                            val cat = cur.getString(2).lowercase()
                            val baseScore = kotlin.math.abs(cur.getDouble(6))
                            val boost = if (category.isNotEmpty() && category != "all" && cat == category) 1.25 else 1.0
                            val finalScore = kotlin.math.round(baseScore * boost * 10000.0) / 10000.0
                            rows.add(finalScore to rowObj(cur.getString(0), cur.getString(1), cur.getString(2), cur.getString(3), cur.getString(4), cur.getString(5), finalScore))
                        }
                    }
                    rows.sortByDescending { it.first }
                }

                val arr = JSArray()
                for ((_, obj) in rows.take(limit)) arr.put(obj)
                call.resolve(
                    JSObject()
                        .put("ok", true)
                        .put("mode", "android_sqlite_fts5_zero_mcp")
                        .put("count", arr.length())
                        .put("results", arr)
                )
            }
        } catch (e: Exception) {
            call.reject("Offline FTS5 error: ${e.message}")
        }
    }

    private fun rowObj(id: String, title: String, cat: String, src: String, cit: String, content: String, score: Double): JSObject =
        JSObject()
            .put("id", id)
            .put("title", title)
            .put("category", cat)
            .put("source", src)
            .put("citation", cit)
            .put("content", content)
            .put("score", score)
}
