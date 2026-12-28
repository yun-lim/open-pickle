package com.openpickle.app.data

import android.content.ClipData
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.media.ExifInterface
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.LruCache
import androidx.annotation.RequiresApi
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.core.content.FileProvider
import com.openpickle.app.R
import com.openpickle.app.data.RuntimeApiClient.FileDto
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** 서버의 상한과 같다. */
internal const val MAX_ATTACHMENTS = 5
private const val MAX_FILE_BYTES = 20 * 1024 * 1024
internal const val PHOTO_LONG_SIDE = 2_048
/** 서버가 만든 영상의 kind. */
internal const val VIDEO = "video"
private const val PICTURE_CACHE_BYTES = 32 * 1024 * 1024
private const val KEEP_MILLIS = 24 * 60 * 60 * 1_000L

/** 사용자에게 그대로 보일 이유. */
internal class AttachmentProblem(message: String) : IOException(message)

internal data class PickedFile(val name: String, val photo: Boolean)

/** 긴 쪽이 [longSide] 를 넘지 않게 줄인 크기. 작은 사진은 키우지 않는다. */
internal fun fitWithin(width: Int, height: Int, longSide: Int): Pair<Int, Int> {
    val long = maxOf(width, height)
    if (long <= longSide) return width to height
    return maxOf(1, width * longSide / long) to maxOf(1, height * longSide / long)
}

/** 서버가 준 이름을 이 기기의 파일 이름으로 쓴다. 다른 폴더를 가리킬 수 없고 확장자는 남는다. */
internal fun localFileName(name: String): String {
    val clean = name.replace(Regex("[/\\\\\\p{Cntrl}]"), "_").trim(' ', '.')
    val dot = clean.lastIndexOf('.')
    if (dot <= 0 || clean.length - dot > 11) return clean.take(60).ifEmpty { "file" }
    return clean.take(dot).take(60) + clean.substring(dot)
}

/** 서버에서 받은 파일을 두는 곳. 하루 지난 것은 [AttachmentFiles.clearOld] 가 지운다. */
internal fun Context.receivedFiles() = File(cacheDir, "attachments")

/**
 * 내보내려고 받은 대화를 두는 곳. 다른 앱은 보낸 파일을 나중에 읽을 수 있어, 대화를 지워도 두고
 * 하루 지난 것만 [AttachmentFiles.clearOld] 가 지운다.
 */
internal fun Context.exportedFiles() = File(receivedFiles(), "export")

private fun Context.shared(file: File): Uri = FileProvider.getUriForFile(this, "$packageName.files", file)

/** 받아 둔 파일을 다른 앱에서 열거나([send] 가 아니면) 다른 앱으로 보내는 화면. */
internal fun Context.fileIntent(file: File, mime: String, send: Boolean): Intent {
    val uri = shared(file)
    val intent = if (send) {
        Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri)
    } else {
        Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
    }
    intent.clipData = ClipData.newRawUri(null, uri)
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    return if (send) Intent.createChooser(intent, null) else intent
}

/** 고른 파일을 서버가 받는 모양으로 올리고, 대화에 붙은 파일을 이 기기에 받아 둔다. */
internal class AttachmentFiles(private val context: Context, private val api: RuntimeApiClient) {
    private val received = context.receivedFiles()
    private val camera = File(context.cacheDir, "camera")
    private val pictures = object : LruCache<String, ImageBitmap>(PICTURE_CACHE_BYTES) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.asAndroidBitmap().allocationByteCount
    }
    private val receiving = Mutex()
    /** 영상은 커서, 받는 동안 사진이 기다리지 않게 따로 받는다. */
    private val receivingVideo = Mutex()

    /** 카메라 앱이 사진을 저장할 주소. */
    fun newCameraPhoto(): Uri {
        camera.mkdirs()
        val name = "photo-${DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss").format(LocalDateTime.now())}.jpg"
        return context.shared(File(camera, name))
    }

    suspend fun describe(uri: Uri): PickedFile = withContext(Dispatchers.IO) {
        val photo = context.contentResolver.getType(uri)?.startsWith("image/") == true
        val name = try {
            context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0) else null }
        } catch (_: RuntimeException) {
            null
        }
        PickedFile(name?.ifBlank { null } ?: if (photo) "사진.jpg" else "파일", photo)
    }

    /** 사진은 방향을 바로잡고 줄여 JPEG 으로 올린다. 이때 촬영 위치 같은 사진 정보는 빠진다. */
    suspend fun upload(uri: Uri): FileDto = withContext(Dispatchers.IO) {
        val picked = describe(uri)
        val bytes = try {
            if (picked.photo) jpeg(uri) else read(uri)
        } catch (error: AttachmentProblem) {
            throw error
        } catch (_: IOException) {
            throw AttachmentProblem(if (picked.photo) "사진을 읽지 못했습니다" else "파일을 읽지 못했습니다")
        } catch (_: SecurityException) {
            throw AttachmentProblem("파일을 다시 골라 주세요")
        }
        val name = if (picked.photo) picked.name.substringBeforeLast('.') + ".jpg" else picked.name
        val mime = if (picked.photo) "image/jpeg" else context.contentResolver.getType(uri)
        val file = try {
            api.uploadFile(name, mime ?: "application/octet-stream", bytes)
        } catch (error: RuntimeHttpException) {
            throw AttachmentProblem(error.errorMessage.takeIf { error.status == 422 } ?: "서버가 파일을 받지 못했습니다")
        } catch (_: IOException) {
            throw AttachmentProblem("올리지 못했습니다. 연결을 확인하세요")
        }
        // 방금 올린 것을 미리보기로 쓰려고 다시 받지 않는다.
        try {
            place(file).writeBytes(bytes)
        } catch (_: IOException) {
            // 저장 공간이 없으면 볼 때 서버에서 받는다. 쓰다 만 파일을 받은 것으로 보지 않게 지운다.
            place(file).delete()
        }
        file
    }

    /** 이미 읽어 둔 그림. 대화를 오르내릴 때 빈자리가 깜빡이지 않게 바로 그린다. */
    fun ready(file: FileDto, longSide: Int): ImageBitmap? = pictures["${file.id}/$longSide"]

    /** 긴 쪽을 [longSide] 까지 줄여 읽은 그림. 영상은 첫 장면이다. 받지 못했거나 읽을 수 없으면 null. */
    suspend fun picture(file: FileDto, longSide: Int): ImageBitmap? = ready(file, longSide) ?: withContext(Dispatchers.IO) {
        val source = try {
            local(file)
        } catch (_: IOException) {
            return@withContext null
        }
        val bitmap = if (file.kind == VIDEO) firstScene(source, longSide) else try {
            decode(Uri.fromFile(source), longSide)
        } catch (_: IOException) {
            // 깨진 파일이 남아 있으면 다시 받기를 눌러도 그 파일을 또 읽는다.
            source.delete()
            null
        }
        bitmap?.asImageBitmap()?.also { pictures.put("${file.id}/$longSide", it) }
    }

    /** 멀쩡한 영상도 이 기기가 읽지 못할 수 있어, 못 읽어도 받은 파일은 그대로 둔다. */
    private fun firstScene(video: File, longSide: Int): Bitmap? {
        val reader = MediaMetadataRetriever()
        return try {
            reader.setDataSource(video.path)
            reader.getFrameAtTime(0)?.let { scene ->
                val (width, height) = fitWithin(scene.width, scene.height, longSide)
                Bitmap.createScaledBitmap(scene, width, height, true)
            }
        } catch (_: RuntimeException) {
            null
        } finally {
            reader.release()
        }
    }

    /** 받은 그대로 사진첩의 앱 이름 앨범에 넣는다. 안드로이드 10 부터는 권한이 필요 없다. */
    @RequiresApi(Build.VERSION_CODES.Q)
    suspend fun saveToPhotos(file: FileDto) = withContext(Dispatchers.IO) {
        val source = local(file)
        val resolver = context.contentResolver
        val video = file.kind == VIDEO
        val folder = if (video) Environment.DIRECTORY_MOVIES else Environment.DIRECTORY_PICTURES
        val collection = MediaStore.VOLUME_EXTERNAL_PRIMARY.let {
            if (video) MediaStore.Video.Media.getContentUri(it) else MediaStore.Images.Media.getContentUri(it)
        }
        val album = "$folder/${context.getString(R.string.app_name)}"
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, localFileName(file.name))
            put(MediaStore.MediaColumns.MIME_TYPE, file.mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, album)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        try {
            val saved = resolver.insert(collection, values) ?: throw IOException()
            try {
                val out = resolver.openOutputStream(saved) ?: throw IOException()
                out.use { to -> source.inputStream().use { it.copyTo(to) } }
                resolver.update(saved, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
            } catch (error: Exception) {
                resolver.delete(saved, null, null)
                throw error
            }
        } catch (error: RuntimeException) {
            throw IOException(error)
        }
    }

    /** 이 파일을 다른 앱에서 열거나([send] 가 아니면) 다른 앱으로 보내는 화면. */
    suspend fun intent(file: FileDto, send: Boolean): Intent =
        context.fileIntent(withContext(Dispatchers.IO) { local(file) }, file.mime, send)

    /** 대화를 지웠다. 받아 둔 파일과 읽어 둔 그림도 지운다. */
    suspend fun forget() = withContext(Dispatchers.IO) {
        pictures.evictAll()
        received.deleteRecursively()
    }

    /** 하루 지난 것을 지운다. 대화의 파일은 볼 때 서버에서 다시 받는다. */
    suspend fun clearOld() = withContext(Dispatchers.IO) {
        val before = System.currentTimeMillis() - KEEP_MILLIS
        for (file in received.walkBottomUp() + camera.walkBottomUp() + context.exportedFiles().walkBottomUp()) {
            if (file.isFile && file.lastModified() < before) file.delete()
            if (file.isDirectory && file.list()?.isEmpty() == true) file.delete()
        }
    }

    private fun place(file: FileDto): File {
        val folder = File(received, file.id.filter { it.isLetterOrDigit() || it == '_' || it == '-' })
        folder.mkdirs()
        return File(folder, localFileName(file.name))
    }

    private suspend fun local(file: FileDto): File = (if (file.kind == VIDEO) receivingVideo else receiving).withLock {
        place(file).also { if (!it.exists()) api.downloadFile(file.id, it) }
    }

    private fun read(uri: Uri): ByteArray {
        val stream = context.contentResolver.openInputStream(uri) ?: throw IOException()
        val out = ByteArrayOutputStream()
        stream.use {
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val count = it.read(buffer)
                if (count < 0) break
                out.write(buffer, 0, count)
                if (out.size() > MAX_FILE_BYTES) throw AttachmentProblem("파일은 20MB 까지 올릴 수 있습니다")
            }
        }
        return out.toByteArray()
    }

    private fun jpeg(uri: Uri): ByteArray {
        var photo = decode(uri, PHOTO_LONG_SIDE)
        if (photo.hasAlpha()) {
            // JPEG 에는 투명이 없어 그대로 바꾸면 검게 나온다.
            val opaque = Bitmap.createBitmap(photo.width, photo.height, Bitmap.Config.ARGB_8888)
            Canvas(opaque).apply { drawColor(Color.WHITE); drawBitmap(photo, 0f, 0f, null) }
            photo = opaque
        }
        val out = ByteArrayOutputStream()
        if (!photo.compress(Bitmap.CompressFormat.JPEG, 90, out)) throw IOException()
        return out.toByteArray()
    }

    private fun decode(uri: Uri, longSide: Int): Bitmap {
        val resolver = context.contentResolver
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            return ImageDecoder.decodeBitmap(ImageDecoder.createSource(resolver, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val (width, height) = fitWithin(info.size.width, info.size.height, longSide)
                decoder.setTargetSize(width, height)
            }
        }
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
        val long = maxOf(options.outWidth, options.outHeight)
        options.inJustDecodeBounds = false
        options.inSampleSize = 1
        while (long / (options.inSampleSize * 2) >= longSide) options.inSampleSize *= 2
        val raw = resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) } ?: throw IOException()
        val turned = resolver.openInputStream(uri)?.use {
            ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
        }
        val matrix = Matrix().apply {
            val scale = minOf(1f, longSide.toFloat() / maxOf(raw.width, raw.height))
            postScale(scale, scale)
            postRotate(
                when (turned) {
                    ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                    ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                    ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                    else -> 0f
                },
            )
        }
        return Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, matrix, true)
    }
}
