package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import org.junit.Assert.assertEquals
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

/** 그림이 오기 전에 잡아 두는 자리. 그림을 받지 않으므로 자리만 보인다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class MessageFilesTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val viewed = mutableListOf<String>()

    private fun photo(id: String, width: Int? = null, height: Int? = null) =
        FileDto(id, "$id.png", "image/png", kind = "image", width = width, height = height)

    private fun show(fromUser: Boolean, vararg photos: FileDto) = compose.setContent {
        OpenPickleTheme {
            BubbleRow(
                ChatBubble("m", fromUser, "그림입니다", attachments = photos.toList(), createdAt = Instant.EPOCH),
                onView = { viewed += it.id },
            )
        }
    }

    private fun place(id: String) = compose.onNode(hasContentDescription("사진 $id.png") and hasClickAction())

    /** 자리의 너비와 높이(dp). */
    private fun size(id: String) = place(id).fetchSemanticsNode().size.let {
        it.width / compose.density.density to it.height / compose.density.density
    }

    @Test
    fun `one picture from the assistant fills the answer in its own shape`() {
        show(false, photo("banner", 1_536, 512))
        val (width, height) = size("banner")
        assertEquals(409f, width, 1f)
        assertEquals(3f, width / height, 0.05f)
        place("banner").performSemanticsAction(SemanticsActions.OnClick)
        assertEquals(listOf("banner"), viewed)
    }

    @Test
    fun `a tall picture stops at half of the screen`() {
        show(false, photo("poster", 768, 1_344))
        val (width, height) = size("poster")
        assertEquals(457f, height, 1f)
        assertEquals(768f / 1_344, width / height, 0.01f)
    }

    @Test
    fun `several pictures stay small`() {
        show(false, photo("a", 1_536, 512), photo("b", 512, 1_536), photo("c"))
        for (id in listOf("a", "b", "c")) assertEquals(132f, size(id).first, 1f)
    }

    @Test
    fun `a picture from the user stays small`() {
        show(true, photo("mine", 1_536, 512))
        assertEquals(132f, size("mine").first, 1f)
        assertEquals(132f, size("mine").second, 1f)
    }

    @Test
    fun `a picture without a size still gets a place`() {
        show(false, photo("old"))
        val (width, height) = size("old")
        assertEquals(4f / 3, width / height, 0.02f)
    }

    @Test
    fun `a very long picture still leaves room to tap`() {
        for ((shape, wanted) in listOf((4_000 to 100) to 6f, (100 to 4_000) to 0.25f, (800 to 0) to 4f / 3, (-1 to -1) to 4f / 3)) {
            assertEquals(wanted, pictureRatio(photo("p", shape.first, shape.second)), 0f)
        }
    }
}
