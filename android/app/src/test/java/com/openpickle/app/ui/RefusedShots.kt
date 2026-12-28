package com.openpickle.app.ui

import android.os.Looper
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.*
import java.time.Instant
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.MainScope
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Test
import org.robolectric.Shadows.shadowOf

/** 서버가 보낸 것을 그대로 그린다. 앞의 앱은 note 를 모른다. */
open class RefusedShots : ShotBase() {
    private val reader = Json { ignoreUnknownKeys = true }
    private fun bytes(name: String) = javaClass.getResourceAsStream("/shots/$name")!!.readBytes()
    private fun sent(name: String) = bytes("$name.json").decodeToString()
        .replace(Regex(""""expires_at":"[^"]*""""), """"expires_at":"${Instant.now().plusSeconds(583)}"""")
    private fun login(name: String) = reader.decodeFromString<LoginRequest>(sent(name))
    private fun handover(name: String) = reader.decodeFromString<Handover>(sent(name))
    private fun screens(name: String) = OkHttpClient.Builder().addInterceptor { chain ->
        val screen = chain.request().url.encodedPath.endsWith("/screen")
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("ok")
            .header("X-Handover-Site", bytes("$name.site").decodeToString())
            .body(if (screen) bytes("$name.jpg").toResponseBody() else """{"items":[${sent(name)}]}""".toResponseBody()).build()
    }.build()

    private fun loginCard(name: String) = shoot(name) {
        Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) { LoginCard(login(name), "9:43", onOpen = {}, onCancel = {}) }
    }
    private fun handoverCard(name: String) = shoot("$name-card") {
        Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) { HandoverCard(handover(name), "9:43", onOpen = {}, onCancel = {}) }
    }
    private fun page() = hasContentDescription("누른 자리가 그대로 눌립니다", substring = true)
    private fun pageArrives() {
        repeat(200) {
            if (compose.onAllNodes(page()).fetchSemanticsNodes().isNotEmpty()) return
            compose.mainClock.advanceTimeByFrame()
            shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
            Thread.sleep(20)
        }
        error("화면이 오지 않았다")
    }
    private fun screen(name: String) = shoot("$name-screen", ::pageArrives) {
        val handovers = remember {
            val info = handover(name)
            BrowserHandovers(HandoverClient(settings, screens(name)), mutableStateOf(info.id), HandoverSessions(MainScope())) {}.also { it.update(info) }
        }
        HandoverScreen(handovers)
    }

    @Test fun card() = loginCard("card")
    @Test fun plain() = loginCard("plain")
    @Test fun blank_site() = loginCard("blank")
    @Test fun offered_card() = handoverCard("offered")
    @Test fun refused_card() = handoverCard("refused")
    @Test fun offered_screen() = screen("offered")
    @Test fun refused_screen() = screen("refused")
}

class RefusedLargeShots : RefusedShots() { override val scale get() = 2f }
