package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.*
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

open class BeforeShots : ShotBase() {
    @Test fun card() = shoot("card") {
        Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) {
            HandoverCard(
                Handover("hov_1", "nid.naver.com", "볼트에 네이버 로그인이 없습니다. 직접 로그인해 주세요", "waiting", 420, 800, Instant.now().plusSeconds(583).toString()),
                "9:43", onOpen = {}, onCancel = {},
            )
        }
    }
    @Test fun vault() = shoot("vault") { VaultSheet(remember { VaultListClient(settings, http) }, remember { VaultInputClient(settings.runtimeUrl, settings.apiToken, http) }) {} }
}

class BeforeLargeShots : BeforeShots() { override val scale get() = 2f }
