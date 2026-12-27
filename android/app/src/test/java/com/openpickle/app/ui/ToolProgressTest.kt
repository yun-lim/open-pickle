package com.openpickle.app.ui

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ToolProgressTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun `설명이 비면 툴 이름으로 보여 준다`() {
        assertEquals("웹페이지 읽기", ToolProgress("browser_open_url", "  ").label)
        assertEquals("모르는툴", ToolProgress("모르는툴", "").label)
        assertEquals("네이버에서 날씨를 찾는 중", ToolProgress("browser_open_url", "네이버에서 날씨를 찾는 중").label)
    }

    @Test
    fun `steps 는 한 줄씩 나눈다`() {
        val value = json.parseToJsonElement("""["네이버에 접속","날씨를 찾음","요약"]""")
        assertEquals(listOf("네이버에 접속", "날씨를 찾음", "요약"), stepLines("steps", value))
    }

    @Test
    fun `빈 줄은 버리고 모두 비면 null`() {
        assertEquals(listOf("하나"), stepLines("steps", json.parseToJsonElement("""[" 하나 ","", "   "]""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""["", "  "]""")))
    }

    @Test
    fun `steps 가 아니거나 배열이 아니면 기존 표시를 쓴다`() {
        assertNull(stepLines("url", json.parseToJsonElement("""["https://a.example"]""")))
        assertNull(stepLines("steps", json.parseToJsonElement(""""네이버에 접속"""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""{"a":1}""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[1,2]""")))
    }
                                                              }
