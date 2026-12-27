package com.openpickle.app.machub

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MacCardTest {
    private val jpeg = hexDecode("ffd8ffe000104a46494600010100ffd9")
    private val elementFacts = mapOf(
        "surface" to "host", "app_bundle_id" to "com.apple.mail", "window_title" to "새 메시지", "ax_role" to "AXButton",
        "ax_label" to "보내기", "target_bounds" to mapOf("x" to 1L, "y" to 2L, "w" to 3L, "h" to 4L), "tier" to "ax",
        "sink_level" to "L2", "sink_reasons" to listOf("mail_send"), "tainted" to true, "taint_sources" to listOf("web_text"),
        "crop_phash" to "dhash64-v1:0000000000000000", "secure_field" to false, "executor_node_id" to EXECUTOR_NODE,
    )

    private fun prepare(action: Record, facts: Record, crop: ByteArray = jpeg) = prepareApproval(
        mapOf(
            "approval_id" to approvalId(1), "action_canonical" to canonicalize(action), "facts_canonical" to canonicalize(facts),
            "crop_jpeg_b64u" to b64uEncode(crop), "target_rect_hash" to "0".repeat(64),
            "request_expires_at" to timestamp(START_MS),
        ),
        "ls_1", 1, EXECUTOR_NODE,
    )

    private fun navigation(url: String): MacCard {
        val body = FakeMac().requestBody(1, "ck_" + "0".repeat(32), START_MS, url)
        return buildMacCard(prepareApproval(body, "ls_1", 1, EXECUTOR_NODE))
    }

    private fun MacCard.value(label: String) = rows.first { it.label == label }.value

    @Test fun `element card separates screen text from verified facts`() {
        val card = buildMacCard(prepare(mapOf("kind" to "ax_press", "tier" to "ax"), elementFacts))
        assertEquals("Mail — 화면 요소 누르기", card.title)
        assertEquals("com.apple.mail", card.value("앱 식별자"))
        assertEquals(listOf("새 메시지", "보내기", "AXButton"), card.screenRows.map { it.value })
        assertEquals(listOf("메일을 보냅니다"), card.reasons)
        assertTrue(card.cautions.any { "웹 페이지 글" in it })
        assertTrue(card.crop!!.contentEquals(jpeg))
    }

    @Test fun `typed text is shown in full and secure text is masked`() {
        val text = "가".repeat(500)
        val action = mapOf("kind" to "ax_set_value", "tier" to "ax", "value" to text, "secure_field" to false)
        assertEquals(text, buildMacCard(prepare(action, elementFacts)).value("입력할 글"))
        val secure = mapOf(
            "kind" to "ax_set_value", "tier" to "ax", "secure_field" to true, "value_len" to 8L, "value_sha256" to "a".repeat(64),
        )
        val card = buildMacCard(prepare(secure, elementFacts + ("secure_field" to true)))
        assertEquals("가려짐 — 보안 입력칸 (8자)", card.value("입력할 글"))
        assertTrue(card.cautions.any { "보안 입력칸" in it })
    }

    @Test fun `element card needs a JPEG crop and an action for the same target`() {
        val press = mapOf("kind" to "ax_press", "tier" to "ax")
        listOf(ByteArray(0), byteArrayOf(1, 2, 3, 4)).forEach { crop ->
            assertEquals(
                RejectCode.BadCrop,
                assertThrows(ApprovalRejected::class.java) { prepare(press, elementFacts, crop) }.code,
            )
        }
        assertEquals(
            RejectCode.ActionFactsMismatch,
            assertThrows(ApprovalRejected::class.java) { prepare(press, elementFacts + ("surface" to "android")) }.code,
        )
    }

    @Test fun `address card shows the whole host and warns about risky addresses`() {
        assertEquals("login.example.com.attacker.example", navigation("https://login.example.com.attacker.example/").value("사이트"))
        assertTrue(navigation("https://example.com/doc").cautions.isEmpty())
        assertTrue(navigation("http://example.com/").cautions.any { "암호화되지 않은" in it })
        assertTrue(navigation("https://xn--pple-43d.com/").cautions.any { "xn--" in it })
        assertTrue(navigation("https://192.0.2.1/").cautions.any { "IP" in it })
        assertTrue(navigation("https://example.com:8443/").cautions.any { "포트" in it })
    }

    @Test fun `address card is refused when facts name another address than the signed action`() {
        val body = FakeMac().requestBody(1, "ck_" + "0".repeat(32), START_MS)
        val swapped = body + ("action_canonical" to canonicalize(mapOf("kind" to "open_url", "url" to "https://evil.example/")))
        assertThrows(ApprovalRejected::class.java) { prepareApproval(swapped, "ls_1", 1, EXECUTOR_NODE) }
    }

    @Test fun `hidden and lookalike characters become visible`() {
        val shown = visualize("pay\u202Eexe\u200B\u3164 \u0430\n")
        assertEquals("pay⟦U+202E⟧exe⟦U+200B⟧⟦U+3164⟧ \u0430↵\n", shown.text)
        assertTrue(TextWarning.HiddenChars in shown.warnings && TextWarning.LookalikeScript in shown.warnings)
        val plain = visualize("보내기 OK")
        assertEquals("보내기 OK", plain.text)
        assertFalse(plain.warnings.isNotEmpty())
    }

    @Test fun `every action kind draws a card`() {
        val point = mapOf("x" to 10L, "y" to 20L)
        val keys = listOf(mapOf("key" to "return", "modifiers" to listOf("cmd")))
        val vm = elementFacts + mapOf("surface" to "vm", "vm_id" to "vm_1", "tier" to "vm")
        val phone = elementFacts + mapOf("surface" to "android", "device_id" to "dev_1", "tier" to "adb")
        val actions = listOf(
            mapOf("kind" to "ax_focus_keys", "tier" to "pid_keys", "keys" to keys) to elementFacts,
            mapOf("kind" to "ax_focus_type", "tier" to "pid_keys", "secure_field" to false, "text" to "a") to elementFacts,
            mapOf("kind" to "shell", "argv" to listOf("ls", "-l"), "cwd" to "/w",
                "sandbox" to mapOf("network" to "blocked", "allowlist_root" to "/w")) to elementFacts,
            mapOf("kind" to "clipboard_paste", "tier" to "ax") to elementFacts,
            mapOf("kind" to "file_export", "src_path" to "/a", "dest" to mapOf("kind" to "path", "ref" to "/b")) to elementFacts,
            mapOf("kind" to "vm_ax_press", "tier" to "vm", "vm_id" to "vm_1") to vm,
            mapOf("kind" to "vm_type", "tier" to "vm", "vm_id" to "vm_1", "text" to "a") to vm,
            mapOf("kind" to "vm_keys", "tier" to "vm", "vm_id" to "vm_1", "keys" to keys) to vm,
            mapOf("kind" to "vm_click", "tier" to "vm", "vm_id" to "vm_1", "frame_id" to "frm_1", "point" to point,
                "button" to "left", "click_count" to 1L) to vm,
            mapOf("kind" to "vm_scroll", "tier" to "vm", "vm_id" to "vm_1", "frame_id" to "frm_1", "point" to point, "dy" to 3L) to vm,
            mapOf("kind" to "vm_open_url", "tier" to "vm", "vm_id" to "vm_1", "url" to "https://example.com/") to vm,
            mapOf("kind" to "vm_launch_app", "tier" to "vm", "vm_id" to "vm_1", "bundle_id" to "com.apple.Notes") to vm,
            mapOf("kind" to "phone_tap", "device_id" to "dev_1", "point" to point) to phone,
            mapOf("kind" to "phone_type", "device_id" to "dev_1", "secure_field" to false, "text" to "a", "submit" to true) to phone,
            mapOf("kind" to "phone_swipe", "device_id" to "dev_1", "direction" to "up", "distance_permille" to 500L) to phone,
            mapOf("kind" to "phone_launch_app", "device_id" to "dev_1", "package" to "com.example") to phone,
        )
        actions.forEach { (action, facts) ->
            val card = buildMacCard(prepare(action, facts))
            assertTrue(card.title, card.title.endsWith(ACTION_HEADLINE.getValue(action["kind"] as String)))
        }
        assertEquals("Cmd+return", buildMacCard(prepare(actions[0].first, elementFacts)).value("보낼 키"))
    }

    @Test fun `every action and reason the schema allows has fixed wording`() {
        val schema = checkNotNull(javaClass.getResourceAsStream("/machub/schema.json")).bufferedReader().readText()
        val definitions = checkNotNull(asObject(parseStrict(schema)))
        fun allowed(name: String) = (definitions.obj(name)["enum"] as List<*>).toSet()
        assertEquals(allowed("SinkReason"), SINK_REASON_TEXT.keys)
        assertEquals(allowed("TaintSource"), TAINT_SOURCE_TEXT.keys)
        assertEquals(allowed("EnrollRejectReason"), ENROLL_REJECT_TEXT.keys)
        assertEquals(allowed("McpApprovalIsolation"), MCP_ISOLATION_TEXT.keys)
        assertEquals(allowed("Surface"), SURFACE_LABEL.keys)
        val kinds = Regex("\"kind\":\\{\"type\":\"string\",\"const\":\"([a-z_]+)\"").findAll(schema).map { it.groupValues[1] }.toSet()
        assertEquals(emptySet<String>(), kinds - ACTION_HEADLINE.keys - setOf("mcp_call", "approval_state"))
    }
}
