package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.FileDto
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Test

class PictureRatioTest {
    private fun ratio(width: Int?, height: Int?) =
        pictureRatio(FileDto("f", "a.png", "image/png", kind = "image", width = width, height = height))

    @Test
    fun `a picture keeps its shape before it arrives`() {
        assertEquals(1.75f, ratio(1_344, 768), 0.001f)
        assertEquals(1f, ratio(1_024, 1_024), 0f)
        assertEquals(768f / 1_344, ratio(768, 1_344), 0.001f)
    }

    @Test
    fun `a very long picture still leaves room to tap`() {
        assertEquals(6f, ratio(4_000, 100), 0f)
        assertEquals(0.25f, ratio(100, 4_000), 0f)
    }

    @Test
    fun `a picture without a size gets a fixed place`() {
        for ((width, height) in listOf(null to null, 800 to null, null to 600, 0 to 600, 800 to 0, -1 to -1)) {
            assertEquals(4f / 3, ratio(width, height), 0f)
        }
        val old = Json.decodeFromString<FileDto>("""{"id":"f","name":"a.png","mime":"image/png","kind":"image"}""")
        assertEquals(4f / 3, pictureRatio(old), 0f)
        val unknown = Json.decodeFromString<FileDto>("""{"id":"f","name":"a.png","mime":"image/png","width":null,"height":null}""")
        assertEquals(4f / 3, pictureRatio(unknown), 0f)
    }
}
