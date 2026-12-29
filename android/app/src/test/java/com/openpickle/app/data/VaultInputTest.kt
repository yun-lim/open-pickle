package com.openpickle.app.data

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class VaultInputTest {
    @Test fun `only HTTPS runtime endpoints without userinfo can receive a vault value`() {
        assertEquals("https://runtime.example/api/v1/vault/items", vaultItemsEndpoint("https://runtime.example/").toString())
        assertEquals("https://runtime.example/pickle/api/v1/vault/items", vaultItemsEndpoint("https://runtime.example/pickle/").toString())
        listOf("http://runtime.example", "http://127.0.0.1", "https://user:password@runtime.example",
            "https://runtime.example?token=fixture", "https://runtime.example#frag").forEach {
            assertNull(vaultItemsEndpoint(it))
        }
    }

    @Test fun `only hosts can scope an entry and labels normalize without keeping blank entries`() {
        assertEquals(listOf("example.com", "login.example.org"), parseVaultDomains("EXAMPLE.com, login.example.org\n"))
        listOf("", "https://example.com", "example.com:443", "evil.example/path", "*.example.com", "-x.example.com", "a..example").forEach {
            assertNull(it, parseVaultDomains(it))
        }
        assertNull(parseVaultDomains((1..21).joinToString(",") { "a$it.example" }))
    }

    @Test fun `request contains only allowed field names and redacts diagnostic string`() {
        val sample = VaultItemInput.create(VaultItemKind.Login, " Test login ", "example.com",
            mapOf("username" to "fixture-user", "password" to "fixture-password"))
        assertNotNull(sample)
        assertFalse(sample.toString().contains("fixture"))
        assertEquals(Json.parseToJsonElement("""{"label":"Test login","kind":"login","domains":["example.com"],"fields":{"username":"fixture-user","password":"fixture-password"}}"""),
            Json.parseToJsonElement(Json.encodeToString(sample!!)))
        assertNull(VaultItemInput.create(VaultItemKind.Login, "Test", "example.com", mapOf("username" to "fixture")))
        assertNull(VaultItemInput.create(VaultItemKind.Card, "Test", "example.com",
            mapOf("number" to "fixture", "exp_month" to "1", "exp_year" to "2030", "cvc" to "fixture")))
    }

    @Test fun `explicit creation receipt is necessary to report success`() {
        assertEquals(VaultSave.Saved, classifyVaultSave(201, """{"id":"vlt_fixture","kind":"login"}""", "login"))
        assertEquals(VaultSave.Unconfirmed, classifyVaultSave(201, """{"id":"vlt_fixture","kind":"card"}""", "login"))
        assertEquals(VaultSave.Unconfirmed, classifyVaultSave(201, "not a receipt", "login"))
        assertEquals(VaultSave.Unconfirmed, classifyVaultSave(200, """{"id":"vlt_fixture","kind":"login"}""", "login"))
        assertEquals(VaultSave.Unconfirmed, classifyVaultSave(503))
        assertEquals(VaultSave.Unavailable, classifyVaultSave(503, """{"detail":{"code":"vault_disabled"}}"""))
        assertEquals(VaultSave.Unavailable, classifyVaultSave(503, """{"error":{"code":"vault_disabled","message":"Unavailable"}}"""))
        assertEquals(VaultSave.Invalid, classifyVaultSave(422, "untrusted response"))
        fun refused(type: String) = classifyVaultSave(422, """{"error":{"details":{"errors":[{"type":"$type","msg":"fixture"}]}}}""")
        assertEquals(VaultSave.Invalid, refused("value_error"))
        assertEquals(VaultSave.WrongKey, refused("totp_key"))
    }
}
