package com.openpickle.app.data

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import com.openpickle.app.ui.chatText
import java.io.File
import java.io.IOException
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

internal enum class ChatDelete {
    Deleted, SignInRequired, Unavailable,

    /** 하고 있는 일이나 승인을 기다리는 일이 있어 서버가 지우지 않았다. */
    Busy,

    /** 답을 받지 못해 지워졌는지 모른다. */
    Unconfirmed,
}

/** 대화를 내보내는 모양. [Text] 는 사람이 읽을 글이고, [Json] 은 서버가 준 그대로다. */
internal enum class RecordFormat(val extension: String, val mime: String) {
    Text("txt", "text/plain"),
    Json("json", "application/json"),
}

/** 하나뿐인 채팅의 기록을 파일로 내보내고 지운다. */
internal class ChatRecords(private val context: Context, private val api: RuntimeApiClient) {

    /** 대화를 모두 담은 파일을 이 앱 안에 받는다. 전에 보낸 파일과 이름이 같아도 덮어쓰지 않는다. */
    suspend fun export(format: RecordFormat): File = withContext(Dispatchers.IO) {
        val folder = File(context.exportedFiles(), UUID.randomUUID().toString())
        if (!folder.mkdirs()) throw IOException("파일을 둘 곳을 만들지 못했습니다")
        val time = DateTimeFormatter.ofPattern("yyyyMMdd-HHmm").format(LocalDateTime.now())
        val json = File(folder, "오픈피클-대화-$time.json").also { api.exportConversation(api.mainConversation().id, it) }
        if (format == RecordFormat.Json) return@withContext json
        try {
            File(folder, "오픈피클-대화-$time.${format.extension}").apply { writeText(chatText(RuntimeJson.decodeFromString(json.readText()))) }
        } finally {
            json.delete()
        }
    }

    /** 받은 파일을 사용자가 고른 곳에 쓴다. 다 쓰지 못한 파일은 남기지 않는다. */
    suspend fun save(file: File, target: Uri): Boolean = withContext(Dispatchers.IO) {
        val resolver = context.contentResolver
        try {
            val out = resolver.openOutputStream(target, "wt") ?: throw IOException()
            out.use { to -> file.inputStream().use { it.copyTo(to) } }
            file.delete()
            true
        } catch (error: Exception) {
            if (error !is IOException && error !is RuntimeException) throw error
            runCatching { DocumentsContract.deleteDocument(resolver, target) }
            false
        }
    }

    suspend fun delete(): ChatDelete {
        val id = try {
            api.mainConversation().id
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            return if (error is RuntimeHttpException && error.status == 401) ChatDelete.SignInRequired else ChatDelete.Unavailable
        }
        val result = try {
            api.deleteConversation(id)
            ChatDelete.Deleted
        } catch (error: RuntimeHttpException) {
            when (error.status) {
                404 -> ChatDelete.Deleted
                409 -> ChatDelete.Busy
                401 -> ChatDelete.SignInRequired
                in 500..599 -> ChatDelete.Unconfirmed
                else -> ChatDelete.Unavailable
            }
        } catch (_: IOException) {
            ChatDelete.Unconfirmed
        }
        if (result == ChatDelete.Deleted) withContext(Dispatchers.IO) { context.forgetFiles() }
        return result
    }
}
