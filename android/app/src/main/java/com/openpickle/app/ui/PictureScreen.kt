package com.openpickle.app.ui

import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.toSize
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.PHOTO_LONG_SIDE
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import kotlinx.coroutines.launch

private const val CLOSER = 2.5f

/** 대화에서 누른 사진을 크게 보는 화면. 채팅 위를 모두 덮는다. */
@Composable
internal fun PictureScreen(file: FileDto, files: AttachmentFiles, onClose: () -> Unit) {
    BackHandler(onBack = onClose)
    val focus = LocalFocusManager.current
    LaunchedEffect(focus) { focus.clearFocus() }
    val scope = rememberCoroutineScope()
    // 화면을 돌린 뒤 또 눌러 같은 사진이 두 장 생기지 않게, 저장을 마친 것은 남긴다.
    var message by rememberSaveable { mutableStateOf<String?>(null) }
    var saved by rememberSaveable { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    val opener = rememberOpener(file, files) { message = it }
    val picture = rememberPicture(file, files, PHOTO_LONG_SIDE)

    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                IconAction(R.drawable.ic_close, "대화로 돌아가기", onClose)
                Text(
                    message.orEmpty(),
                    Modifier.weight(1f).padding(horizontal = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    IconAction(R.drawable.ic_download, "사진첩에 저장", {
                        if (saving || saved) return@IconAction
                        saving = true
                        // 또 실패해도 화면과 화면 읽기 프로그램에 다시 알린다.
                        message = null
                        scope.launch {
                            message = try {
                                files.saveToPhotos(file)
                                saved = true
                                "사진첩에 저장했습니다."
                            } catch (_: IOException) {
                                "사진첩에 저장하지 못했습니다."
                            } finally {
                                saving = false
                            }
                        }
                    })
                }
                IconAction(R.drawable.ic_share, "다른 앱으로 보내기", { opener.start(send = true) })
            }
            Box(
                Modifier.weight(1f).fillMaxWidth().background(LocalOpenPickleColors.current.surfaceSubtle),
                contentAlignment = Alignment.Center,
            ) {
                val image = picture.image
                when {
                    image != null -> Zoomable(image, "사진 ${file.name}")
                    picture.failed -> Box(Modifier.clickable(role = Role.Button, onClick = picture.retry)) { PictureFailed() }
                    else -> CircularProgressIndicator(color = MaterialTheme.colorScheme.onSurfaceVariant, strokeWidth = 2.dp)
                }
            }
        }
    }
}

/** 두 손가락이나 두 번 눌러 키우고, 키운 채로 밀어서 본다. */
@Composable
private fun Zoomable(image: ImageBitmap, description: String) {
    var view by remember(image) { mutableStateOf(PageView(image.width, image.height)) }
    Canvas(
        Modifier
            .fillMaxSize()
            .clipToBounds()
            .onSizeChanged { view = view.resized(it.toSize(), null) }
            .semantics {
                contentDescription = description
                role = Role.Image
            }
            .pointerInput(image) {
                detectTransformGestures { center, pan, zoom, _ -> view = view.zoomed(center, pan, zoom) }
            }
            .pointerInput(image) {
                detectTapGestures(
                    onDoubleTap = { view = view.zoomed(it, Offset.Zero, if (view.scale > 1f) 1 / view.scale else CLOSER) },
                )
            },
    ) {
        drawImage(
            image,
            dstOffset = IntOffset(view.origin.x.toInt(), view.origin.y.toInt()),
            dstSize = IntSize(view.size.width.toInt(), view.size.height.toInt()),
        )
    }
}
