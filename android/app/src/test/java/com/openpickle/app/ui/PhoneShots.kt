package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.Density
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.PhoneKind
import com.openpickle.app.data.PhoneSettingsStore
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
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

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class PhoneShots {
    private val app = RuntimeEnvironment.getApplication()
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    private data class Shot(val name: String, val page: SettingsPage, val dark: Boolean, val scale: Float)

    @Test fun shoot() {
        shadowOf(app).grantPermissions(PhoneKind.Contacts.permission)
        PhoneSettingsStore(app).refused(PhoneKind.Calendar)
        var shot by mutableStateOf<Shot?>(null)
        compose.setContent {
            shot?.let {
                key(it) {
                    CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, it.scale)) {
                        OpenPickleTheme(it.dark) {
                            SettingsSheets(it.page, ConnectionSettings("http://127.0.0.1:9", "fixture-only"), {}, {}, {}, {}) {
                                NotificationRow(true, false, {}, {})
                            }
                        }
                    }
                }
            }
        }
        val out = File(System.getenv("SHOT_DIR")!!).apply { mkdirs() }
        val looks = listOf(Triple("light", false, 1f), Triple("dark", true, 1f), Triple("large", false, 2f))
        for ((name, dark, scale) in looks) for (page in listOf(SettingsPage.Phone, SettingsPage.Home)) {
            compose.runOnIdle { shot = Shot("$name-$page", page, dark, scale) }
            compose.mainClock.advanceTimeBy(2_000)
            compose.waitForIdle()
            compose.runOnIdle {
                val view = ShadowDialog.getShownDialogs().last { it.isShowing }.window!!.decorView
                val image = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
                view.draw(Canvas(image))
                File(out, "$name-$page.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
        }
    }
}
