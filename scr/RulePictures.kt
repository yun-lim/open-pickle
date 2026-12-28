package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.RuleClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.rules.RuleChain
import org.junit.rules.TestRule
import org.junit.runner.RunWith
import org.junit.runners.model.Statement
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

@OptIn(ExperimentalTestApi::class, ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class RulePictures {
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
    private val ready = TestRule { base, description ->
        object : Statement() {
            override fun evaluate() {
                val app = RuntimeEnvironment.getApplication()
                shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
                RuntimeEnvironment.setFontScale(if (description.methodName.startsWith("large")) 2f else 1f)
                base.evaluate()
            }
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(ready).around(compose)

    private fun shoot(name: String) = compose.runOnUiThread {
        val view = ShadowDialog.getLatestDialog().window!!.decorView
        val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        Canvas(picture).apply { drawColor(0xFF999999.toInt()); view.draw(this) }
        File("build/pictures").apply { mkdirs() }.resolve("$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun edit(name: String) {
        val items = """{"items":[{"id":"r1","instruction":"답은 세 줄 안으로","said":"앞으로 짧게 답해 줘","enabled":true},{"id":"r2","instruction":"아침 브리핑에는 미세먼지도 적기","said":"앞으로 아침에 미세먼지도 알려 줘","enabled":false}]}"""
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture").body(items.toResponseBody()).build()
        }.build()
        compose.setContent { OpenPickleTheme { RuleSheet(RuleClient(ConnectionSettings("https://example.test", "fixture-only"), http), {}, {}) } }
        val row = hasText("아침 브리핑에는 미세먼지도 적기") and hasClickAction()
        compose.waitUntil("목록", 20_000) { compose.onAllNodes(row).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(row).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitUntil("고치기", 20_000) { compose.onAllNodes(hasText("규칙 고치기")).fetchSemanticsNodes().isNotEmpty() }
        compose.waitForIdle()
        shoot(name)
        println("#### $name")
    }

    @Test @Config(qualifiers = "ko-w360dp-h780dp-xxhdpi") fun light() = edit("light")
    @Test @Config(qualifiers = "ko-w360dp-h780dp-night-xxhdpi") fun dark() = edit("dark")
    @Test @Config(qualifiers = "ko-w360dp-h780dp-xxhdpi") fun large() = edit("large")
}
