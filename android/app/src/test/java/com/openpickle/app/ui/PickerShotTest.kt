package com.openpickle.app.ui

import android.app.Dialog
import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import androidx.activity.ComponentActivity
import com.openpickle.app.R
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

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-rKR-w411dp-h914dp-420dpi")
class PickerShotTest {
    private fun shoot(kind: String) {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        val activity = Robolectric.buildActivity(ComponentActivity::class.java).setup().get()
        val out = File("build/shots").apply { mkdirs() }
        fun save(name: String, dialog: Dialog) {
            dialog.show()
            shadowOf(Looper.getMainLooper()).idleFor(1, TimeUnit.SECONDS)
            val view = dialog.window!!.decorView
            val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
            Canvas(bitmap).apply { drawColor(0xFF888888.toInt()) }.also(view::draw)
            File(out, "$kind-$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
            dialog.dismiss()
        }
        val style = R.style.Theme_OpenPickle_Picker
        save("date", DatePickerDialog(activity, style, null, 2026, 11, 28).also { it.datePicker.maxDate = java.time.Instant.parse("2026-12-28T12:00:00Z").toEpochMilli() })
        save("time", TimePickerDialog(activity, style, null, 9, 30, false))
        save("time24", TimePickerDialog(activity, style, null, 21, 5, true))
        activity.pickTime(java.time.LocalTime.of(9, 30)) {}
        val typed = org.robolectric.shadows.ShadowDialog.getLatestDialog()
        typed.findViewById<android.view.View>(android.content.res.Resources.getSystem().getIdentifier("toggle_mode", "id", "android")).performClick()
        save("typed", typed)
    }

    @Test fun light() = shoot("light")
    @Test @Config(qualifiers = "+night") fun dark() = shoot("dark")
}
