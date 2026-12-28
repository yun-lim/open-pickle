package com.openpickle.app.ui

import android.content.ComponentName
import android.content.res.Resources
import android.graphics.Color
import android.view.View
import android.widget.TextView
import androidx.activity.ComponentActivity
import java.time.LocalTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowDialog

/** 시각을 직접 적는 창의 제목이 앱의 바탕에서 보이는지. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class TimePickerTest {
    private fun id(name: String) = Resources.getSystem().getIdentifier(name, "id", "android")

    private fun titleColor(): Int {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        Robolectric.buildActivity(ComponentActivity::class.java).setup().get().pickTime(LocalTime.of(9, 0)) {}
        val dialog = ShadowDialog.getLatestDialog()
        dialog.findViewById<View>(id("toggle_mode")).performClick()
        val title = dialog.findViewById<TextView>(id("input_header"))
        assertTrue("직접 적는 창이 열렸다", title.isShown)
        return title.currentTextColor
    }

    @Test
    fun `밝은 화면에서는 어두운 글자다`() = assertEquals(Color.parseColor("#111113"), titleColor())

    @Test
    @Config(qualifiers = "night")
    fun `어두운 화면에서는 밝은 글자다`() = assertEquals(Color.parseColor("#F5F5F7"), titleColor())
}
