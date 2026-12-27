package com.openpickle.app.ui

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ToolProgressTest {
    private val json = Json { ignoreUnknownKeys = true }

    /** 서버 `browser_act` 가 승인 카드로 보내는 실제 모양. */
    private val realAct = """
        {"site": "example.com", "steps": [
          {"action": "fill", "ref": 3, "name": "이름", "text": "홍길동"},
          {"action": "fill_vault", "ref": 5, "name": "비밀번호", "item_id": "vault_1", "item_label": "네이버", "field": "password"},
          {"action": "select", "ref": 6, "name": "인원", "text": "2명"},
          {"action": "check", "ref": 7, "name": "개인정보 동의"},
          {"action": "click", "ref": 9, "name": "예약하기"}
        ]}
    """.trimIndent()

    @Test
    fun `설명이 비면 툴 이름으로 보여 준다`() {
        assertEquals("web_search", ToolProgress("web_search", "  ").label)
        assertEquals("네이버에서 날씨를 찾는 중", ToolProgress("browser_open_url", "네이버에서 날씨를 찾는 중").label)
    }

    @Test
    fun `서버가 보내는 steps 를 한 줄씩 읽는다`() {
        val steps = (json.parseToJsonElement(realAct) as JsonObject)["steps"]!!
        assertEquals(
            listOf(
                "'이름' 칸에 \"홍길동\" 입력",
                "'비밀번호' 칸에 볼트의 '네이버' 비밀번호 입력",
                "'인원'에서 \"2명\" 고르기",
                "'개인정보 동의' 체크",
                "'예약하기' 누르기",
            ),
            stepLines("steps", steps),
        )
    }

    @Test
    fun `나머지 동작도 줄로 만든다`() {
        val steps = json.parseToJsonElement(
            """[{"action":"uncheck","ref":1,"name":"광고"},{"action":"enter","ref":2,"name":"검색"},""" +
                """{"action":"fill_vault","ref":3,"name":"코드","item_label":"네이버","field":"select"}]""",
        )
        assertEquals(
            listOf("'광고' 체크 풀기", "'검색' 칸에서 엔터", "'코드' 칸에 볼트의 '네이버' 값 입력"),
            stepLines("steps", steps),
        )
    }

    @Test
    fun `모르는 모양이 섞이면 전체를 기존 표시로 되돌린다`() {
        // 글자와 객체가 섞인 배열. 하나도 빠뜨리지 않으려면 JSON 으로 보여야 한다.
        assertNull(stepLines("steps", json.parseToJsonElement("""["네이버에 접속", {"action": "click", "ref": 1, "name": "결제"}]""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[{"action": "click", "ref": 1, "name": "결제", "unknown": 1}]""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[{"action": "swipe", "ref": 1, "name": "결제"}]""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[{"action": "click", "ref": 1}]""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[{"action": "fill", "ref": 1, "name": "이름"}]""")))
    }

    @Test
    fun `steps 가 아니거나 배열이 아니면 기존 표시를 쓴다`() {
        assertNull(stepLines("url", json.parseToJsonElement("""[{"action":"click","ref":1,"name":"결제"}]""")))
        assertNull(stepLines("steps", json.parseToJsonElement(""""네이버에 접속"""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""{"a":1}""")))
        assertNull(stepLines("steps", json.parseToJsonElement("""[]""")))
    }

    @Test
    fun `보이지 않는 글자는 드러낸다`() {
        val steps = json.parseToJsonElement("""[{"action":"fill","ref":1,"name":"이름","text":"홍\u200B길동\n"}]""")
        val line = stepLines("steps", steps)!!.single()
        // 줄바꿈은 눈에 보이는 \n 표기로 드러난다.
        assertTrue(line, line.contains("""\n"""))
    }
                                                              }
