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

open class LoginShots : ShotBase() {
    private fun login() = LoginRequest(
        "lgn_1", "naver.com", "nid.naver.com", "waiting", Instant.now().plusSeconds(583).toString(),
        action = "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다",
    )
    private fun fake() = login().copy(
        site = "rnicrosoft.com", host = "login.rnicrosoft.com",
        caution = "microsoft.com 과 이름이 비슷하지만 다른 사이트입니다",
    )
    private fun moved() = login().copy(
        site = "shop.example", host = "store-b.shop.example", itemLabel = "shop.example", action = null,
        caution = "저장한 곳(store-a.shop.example)과 다른 주소입니다",
    )
    private fun cards(login: LoginRequest) = LoginCards(LoginClient(settings, http), mutableStateOf("lgn_1"), {}).also { it.update(login) }

    private fun fillLogin() {
        type("아이디 또는 이메일", "pickle.user")
        type("비밀번호", "fixture-1234")
    }

    @Test fun card() = shoot("card") {
        Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) {
            LoginCard(login(), "9:43", onOpen = {}, onCancel = {})
            LoginCard(fake(), "9:43", onOpen = {}, onCancel = {})
        }
    }
    private fun blank() = login().copy(site = null, host = null, action = null)
    @Test fun blankcard() = shoot("blankcard") { Column(Modifier.fillMaxWidth().padding(vertical = 16.dp)) { LoginCard(blank(), "9:43", onOpen = {}, onCancel = {}) } }
    @Test fun blank_sheet() = shoot("blank", { type("사이트 주소", "github.com"); fillLogin() }) { val c = remember { cards(blank()) }; LoginSheet(c) }
    @Test fun sheet() = shoot("sheet", ::fillLogin) { val c = remember { cards(login()) }; LoginSheet(c) }
    @Test fun lookalike() = shoot("lookalike") { val c = remember { cards(fake()) }; LoginSheet(c) }
    @Test fun moved_host() = shoot("moved") { val c = remember { cards(moved()) }; LoginSheet(c) }
    @Test fun vault() = shoot("vault") { VaultSheet(remember { VaultListClient(settings, http) }, remember { VaultInputClient(settings.runtimeUrl, settings.apiToken, http) }) {} }
    @Test fun fix() = shoot("fix") {
        VaultInputDialog(remember { VaultInputClient(settings.runtimeUrl, settings.apiToken, http) }, VaultItem("vlt_1", "login", "naver.com", listOf("naver.com"))) {}
    }
}

class LoginLargeShots : LoginShots() { override val scale get() = 2f }
