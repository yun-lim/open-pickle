package com.openpickle.app.ui

import android.app.Dialog
import android.content.ComponentName
import android.content.res.Resources
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.SCHEDULE_ONCE
import com.openpickle.app.data.ScheduleDraft
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.util.concurrent.TimeUnit
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class PickerPictures {
    private fun id(name: String) = Resources.getSystem().getIdentifier(name, "id", "android")
    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }
    private fun idle() = repeat(40) { shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
    private fun words(view: View): List<String> = when (view) {
        is TextView -> if (view.isShown) listOf("${view.text}#%08x".format(view.currentTextColor)) else emptyList()
        is ViewGroup -> (0 until view.childCount).flatMap { words(view.getChildAt(it)) }
        else -> emptyList()
    }

    private fun walk(look: String) {
        if (look == "dark") RuntimeEnvironment.setQualifiers("+night")
        if (look == "large") RuntimeEnvironment.setFontScale(1.6f)
        if (look == "english") RuntimeEnvironment.setQualifiers("+en")
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        val activity = Robolectric.buildActivity(ComponentActivity::class.java).setup().get()
        activity.setContent {
            OpenPickleTheme { Surface(Modifier.fillMaxSize()) { Column(Modifier.padding(20.dp)) {
                ScheduleEditor(ScheduleDraft(type = SCHEDULE_ONCE), true, null, true) {}
            } } }
        }
        idle()
        fun press(label: String) = activity.window.decorView.compose()!!.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true)
            .first { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().any { it.text == label } && n.config.getOrNull(SemanticsActions.OnClick) != null }
            .config[SemanticsActions.OnClick].action!!()
        fun shoot(name: String) {
            idle()
            val dialog: Dialog = ShadowDialog.getLatestDialog()
            val view = activity.window.decorView
            val over = dialog.window!!.decorView
            val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
            Canvas(picture).apply {
                view.draw(this); drawColor(0x99000000.toInt())
                translate((view.width - over.width) / 2f, (view.height - over.height) / 2f); over.draw(this)
            }
            val out = File("build/find-pictures").apply { mkdirs() }
            File(out, "$look-$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
            println("#### $look-$name ${words(over)}")
        }
        press("날짜"); shoot("p1-date")
        ShadowDialog.getLatestDialog().findViewById<View>(id("date_picker_header_year")).performClick(); shoot("p2-year")
        ShadowDialog.getLatestDialog().dismiss()
        press("시각"); shoot("p3-time")
        ShadowDialog.getLatestDialog().findViewById<View>(id("toggle_mode")).performClick(); shoot("p4-typed")
        ShadowDialog.getLatestDialog().dismiss()
    }

    @Test fun light() = walk("light")
    @Test fun dark() = walk("dark")
    @Test fun large() = walk("large")
    @Test fun english() = walk("english")
}
