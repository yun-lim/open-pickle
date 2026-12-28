package com.openpickle.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.PHOTO_LONG_SIDE
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.LocalOpenPickleColors

/** 붙인 영상의 원본을 열 수 없을 때, 비서에게 보낸 장면을 한 장씩 넘겨 보는 화면. 채팅 위를 모두 덮으므로 [waiting] 에 가려진 카드를 알리는 줄을 둔다. */
@Composable
internal fun ScenesScreen(file: FileDto, files: AttachmentFiles, waiting: @Composable () -> Unit = {}, onClose: () -> Unit) {
    BackHandler(onBack = onClose)
    val focus = LocalFocusManager.current
    LaunchedEffect(focus) { focus.clearFocus() }
    val pager = rememberPagerState { file.scenesMs.size }

    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                IconAction(R.drawable.ic_close, "대화로 돌아가기", onClose)
                Text(
                    "원본을 열 수 없어 보낸 장면만 보입니다.",
                    Modifier.weight(1f).padding(horizontal = 4.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            waiting()
            HorizontalPager(
                pager,
                Modifier.weight(1f).fillMaxWidth().background(LocalOpenPickleColors.current.surfaceSubtle),
            ) { Scene(file, files, it) }
            Text(
                "${clockText(file.scenesMs[pager.currentPage])} · 장면 ${pager.currentPage + 1}/${file.scenesMs.size}",
                Modifier.align(Alignment.CenterHorizontally).padding(vertical = 16.dp),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun Scene(file: FileDto, files: AttachmentFiles, number: Int) {
    val picture = rememberPicture(file, files, PHOTO_LONG_SIDE, scene = number)
    val image = picture.image
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        when {
            image != null -> Image(
                image, "${clockText(file.scenesMs[number])} 의 장면", Modifier.fillMaxSize(), contentScale = ContentScale.Fit,
            )
            picture.failed -> Box(Modifier.clickable(role = Role.Button, onClick = picture.retry)) { PictureFailed() }
            else -> CircularProgressIndicator(color = MaterialTheme.colorScheme.onSurfaceVariant, strokeWidth = 2.dp)
        }
    }
}
