package org.nexusos.mobile

import android.content.ContentValues
import android.database.sqlite.SQLiteDatabase
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.io.File
import java.util.UUID

/**
 * Local-First Chat & Laptop Log Storage (`chat_history.db`, SQLite WAL + FTS5).
 * Strictly isolated from read-only `cyber_corpus_lite.db` AND strictly scoped
 * between `scope='chat'` and `scope='laptop'`. Zero cloud upload.
 */
@CapacitorPlugin(name = "ChatHistory")
class ChatHistoryPlugin : Plugin() {
    companion object {
        const val DB_NAME = "chat_history.db"
    }

    private fun openDb(): SQLiteDatabase {
        val dbFile = File(context.filesDir, DB_NAME)
        val db = SQLiteDatabase.openOrCreateDatabase(dbFile, null)
        db.execSQL("PRAGMA foreign_keys=ON;")
        db.execSQL("PRAGMA journal_mode=WAL;")
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL CHECK (scope IN ('chat', 'laptop')),
                title TEXT NOT NULL,
                pinned INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'source')),
                content TEXT NOT NULL,
                sources_json TEXT NOT NULL DEFAULT '[]',
                created_at INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                message_id UNINDEXED, content, tokenize = 'porter unicode61'
            )
            """.trimIndent()
        )
        return db
    }

    private fun validScope(raw: String?): String = if (raw == "laptop") "laptop" else "chat"

    @PluginMethod
    fun listConversations(call: PluginCall) {
        val scope = validScope(call.getString("scope", "chat"))
        val q = (call.getString("query", "") ?: "").trim()
        openDb().use { db ->
            val arr = JSArray()
            val sql = if (q.isEmpty()) {
                "SELECT id,scope,title,pinned,created_at,updated_at FROM conversations WHERE scope=? ORDER BY pinned DESC, updated_at DESC LIMIT 100"
            } else {
                "SELECT id,scope,title,pinned,created_at,updated_at FROM conversations WHERE scope=? AND LOWER(title) LIKE ? ORDER BY pinned DESC, updated_at DESC LIMIT 100"
            }
            val args = if (q.isEmpty()) arrayOf(scope) else arrayOf(scope, "%${q.lowercase()}%")
            db.rawQuery(sql, args).use { cur ->
                while (cur.moveToNext()) {
                    arr.put(
                        JSObject()
                            .put("id", cur.getString(0))
                            .put("scope", cur.getString(1))
                            .put("title", cur.getString(2))
                            .put("pinned", cur.getInt(3) == 1)
                            .put("createdAt", cur.getLong(4))
                            .put("updatedAt", cur.getLong(5))
                    )
                }
            }
            call.resolve(JSObject().put("ok", true).put("conversations", arr))
        }
    }

    @PluginMethod
    fun createConversation(call: PluginCall) {
        val scope = validScope(call.getString("scope", "chat"))
        val title = (call.getString("title", if (scope == "laptop") "Laptop Session" else "New Chat") ?: "New Chat").take(80)
        val id = UUID.randomUUID().toString()
        val now = System.currentTimeMillis()
        openDb().use { db ->
            val cv = ContentValues().apply {
                put("id", id)
                put("scope", scope)
                put("title", title)
                put("pinned", 0)
                put("created_at", now)
                put("updated_at", now)
            }
            db.insertOrThrow("conversations", null, cv)
        }
        call.resolve(JSObject().put("ok", true).put("id", id).put("scope", scope).put("title", title))
    }

    @PluginMethod
    fun getMessages(call: PluginCall) {
        val convId = (call.getString("conversationId", "") ?: "").trim()
        val limit = (call.getInt("limit", 120) ?: 120).coerceIn(1, 500)
        if (convId.isEmpty()) {
            call.reject("conversationId required")
            return
        }
        openDb().use { db ->
            val arr = JSArray()
            db.rawQuery(
                "SELECT id,role,content,sources_json,created_at FROM messages WHERE conversation_id=? ORDER BY created_at ASC LIMIT ?",
                arrayOf(convId, limit.toString())
            ).use { cur ->
                while (cur.moveToNext()) {
                    arr.put(
                        JSObject()
                            .put("id", cur.getString(0))
                            .put("role", cur.getString(1))
                            .put("content", cur.getString(2))
                            .put("sourcesJson", cur.getString(3))
                            .put("createdAt", cur.getLong(4))
                    )
                }
            }
            call.resolve(JSObject().put("ok", true).put("messages", arr))
        }
    }

    @PluginMethod
    fun appendMessage(call: PluginCall) {
        val convId = (call.getString("conversationId", "") ?: "").trim()
        val role = (call.getString("role", "user") ?: "user").lowercase()
        val content = (call.getString("content", "") ?: "").take(8000)
        val sourcesJson = call.getString("sourcesJson", "[]") ?: "[]"
        if (convId.isEmpty() || role !in setOf("user", "assistant", "system", "source")) {
            call.reject("Invalid conversationId or role")
            return
        }
        val msgId = UUID.randomUUID().toString()
        val now = System.currentTimeMillis()
        openDb().use { db ->
            val cv = ContentValues().apply {
                put("id", msgId)
                put("conversation_id", convId)
                put("role", role)
                put("content", content)
                put("sources_json", sourcesJson)
                put("created_at", now)
            }
            db.insertOrThrow("messages", null, cv)
            db.execSQL("INSERT INTO messages_fts (message_id, content) VALUES (?, ?)", arrayOf(msgId, content))
            db.execSQL("UPDATE conversations SET updated_at=? WHERE id=?", arrayOf(now, convId))
        }
        call.resolve(JSObject().put("ok", true).put("id", msgId).put("createdAt", now))
    }

    @PluginMethod
    fun renameConversation(call: PluginCall) {
        val convId = (call.getString("conversationId", "") ?: "").trim()
        val title = (call.getString("title", "") ?: "").trim().take(80)
        if (convId.isEmpty() || title.isEmpty()) {
            call.reject("conversationId and title required")
            return
        }
        openDb().use { db ->
            db.execSQL("UPDATE conversations SET title=? WHERE id=?", arrayOf(title, convId))
        }
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun deleteConversation(call: PluginCall) {
        val convId = (call.getString("conversationId", "") ?: "").trim()
        openDb().use { db ->
            db.execSQL(
                "DELETE FROM messages_fts WHERE message_id IN (SELECT id FROM messages WHERE conversation_id=?)",
                arrayOf(convId)
            )
            db.execSQL("DELETE FROM conversations WHERE id=?", arrayOf(convId))
        }
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun exportConversation(call: PluginCall) {
        val convId = (call.getString("conversationId", "") ?: "").trim()
        openDb().use { db ->
            val sb = StringBuilder()
            db.rawQuery("SELECT title, scope FROM conversations WHERE id=?", arrayOf(convId)).use { cur ->
                if (!cur.moveToFirst()) {
                    call.reject("Conversation not found")
                    return
                }
                sb.append("# ${cur.getString(0)} (${cur.getString(1)})\n\n")
            }
            db.rawQuery(
                "SELECT role, content FROM messages WHERE conversation_id=? ORDER BY created_at ASC",
                arrayOf(convId)
            ).use { cur ->
                while (cur.moveToNext()) {
                    sb.append("**${cur.getString(0).uppercase()}:**\n${cur.getString(1)}\n\n")
                }
            }
            call.resolve(JSObject().put("ok", true).put("markdown", sb.toString()))
        }
    }
}
