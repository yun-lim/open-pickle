package com.openpickle.app.data

import android.Manifest
import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.provider.ContactsContract
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** 폰의 연락처나 캘린더 대신 [rows] 를 돌려준다. */
class PhoneRows : ContentProvider() {
    val rows = mutableListOf<Map<String, Any?>>()
    var asked: Uri? = null
    var where: String? = null
    /** 읽는 사이에 일어나는 일 */
    var meanwhile: () -> Unit = {}

    override fun onCreate() = true
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri = error("읽기만 한다")
    override fun update(uri: Uri, values: ContentValues?, where: String?, args: Array<String>?): Int = error("읽기만 한다")
    override fun delete(uri: Uri, where: String?, args: Array<String>?): Int = error("읽기만 한다")
    override fun query(uri: Uri, columns: Array<String>?, where: String?, args: Array<String>?, order: String?): Cursor {
        asked = uri
        this.where = where
        meanwhile()
        return MatrixCursor(columns!!).also { cursor -> rows.forEach { row -> cursor.addRow(columns.map(row::get)) } }
    }
}

internal fun PhoneRows.person(id: Long, name: String, vararg data: Pair<String, List<Any?>>) = data.forEach { (type, values) ->
    rows += mapOf("contact_id" to id, "display_name" to name, "mimetype" to "vnd.android.cursor.item/$type") +
        values.mapIndexed { at, value -> "data${at + 1}" to value }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PhoneContactsTest {
    private fun one(name: String, company: String = "", title: String = "", nickname: String = "", vararg numbers: String) =
        PhoneContact(name, nickname, company, title, numbers.map { PhoneNumber(it) })

    private val people = listOf(
        one("김철수", "한빛상사", "대리", numbers = arrayOf("010-1234-5678")),
        one("김영희 대리", numbers = arrayOf("010-2222-3333")),
        one("김민수과장", numbers = arrayOf("010-4444-5555")),
        one("박지훈", "새빛전자 영업1팀", "책임연구원", numbers = arrayOf("+82 10-7777-8888")),
        one("이대리운전", numbers = arrayOf("1577-1577")),
        one("엄마❤️", numbers = arrayOf("010-9999-0000")),
        one("지수 어머니", numbers = arrayOf("010-9999-1111")),
        one("울 맘", numbers = arrayOf("010-9999-2222")),
        one("맘스터치 강남점", numbers = arrayOf("02-555-1234")),
        one("Kim, Jane", "Acme", nickname = "제인", numbers = arrayOf("+1 415 555 0100")),
        one("최 사장님", numbers = arrayOf("010-3131-3131")),
    )

    private fun found(vararg names: String) = people.matching(names.toList()).map { it.name }

    @Test
    fun `성이나 이름에 직함을 붙여 불러도 찾는다`() {
        assertEquals(listOf("김영희 대리", "김철수"), found("김대리"))
        assertEquals(listOf("김영희 대리", "김철수"), found("김 대리님").sorted())
        assertEquals(listOf("김철수"), found("김철수 대리"))
        assertEquals(listOf("김철수"), found("철수 대리님"))
        assertEquals(listOf("김철수"), found("한빛 김대리"))
        assertEquals(listOf("김민수과장"), found("김과장"))
        assertEquals(listOf("박지훈"), found("박책임"))
        assertEquals(listOf("최 사장님"), found("최사장"))
        assertEquals(emptyList<String>(), found("박대리"))
        assertEquals(emptyList<String>(), found("김부장"))
    }

    @Test
    fun `이름이 똑같은 사람부터고 여러 이름 가운데 하나만 맞아도 된다`() {
        assertEquals(listOf("엄마❤️", "울 맘", "지수 어머니"), found("엄마", "어머니", "맘"))
        assertEquals("한 글자로 다른 낱말의 앞부분을 찾지 않는다", listOf("울 맘"), found("맘"))
        assertEquals(listOf("Kim, Jane"), found("jane kim"))
        assertEquals(listOf("Kim, Jane"), found("제인"))
        assertEquals(listOf("김철수"), found("한빛상사"))
        assertEquals(emptyList<String>(), found("❤️", "없는 사람"))
    }

    @Test
    fun `번호로도 찾고 국가 번호는 같은 번호로 본다`() {
        assertEquals(listOf("박지훈"), found("010-7777-8888"))
        assertEquals(listOf("김철수"), found("+82 10 1234 5678"))
        assertEquals(listOf("김철수"), found("5678"))
        assertEquals("세 자리로는 찾지 않는다", emptyList<String>(), found("010"))
    }

    @Test
    fun `메일 주소로도 찾지만 주소의 일부로는 찾지 않는다`() {
        val saved = people + one("정하늘").copy(emails = listOf("sky@example.org", "Kim@Example.com"))
        fun found(name: String) = saved.matching(listOf(name)).map { it.name }
        assertEquals(listOf("정하늘"), found("kim@example.com"))
        assertEquals(listOf("Kim, Jane"), found("kim"))
        assertEquals(emptyList<String>(), found("lee@example.com"))
    }

    @Test
    fun `같은 사람을 두 번 저장했으면 하나고 번호가 다르면 둘이다`() {
        val twice = listOf(one("김철수", numbers = arrayOf("010-1234-5678")), one("김철수", numbers = arrayOf("+82 10 1234 5678")))
        assertEquals(1, twice.matching(listOf("김철수")).size)
        assertEquals(2, (twice + one("김철수", numbers = arrayOf("010-0000-0000"))).matching(listOf("김철수")).size)
    }

    @Test
    fun `폰의 연락처를 사람마다 하나로 읽고 메모와 주소는 묻지 않는다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        val phone = Robolectric.setupContentProvider(PhoneRows::class.java, ContactsContract.AUTHORITY)
        phone.person(
            7, "김철수",
            "name" to listOf("김철수"),
            "nickname" to listOf("철이"),
            "organization" to listOf("한빛상사", 1, null, "대리"),
            "phone_v2" to listOf("010-1234-5678", ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE, null),
            "phone_v2" to listOf("01012345678", ContactsContract.CommonDataKinds.Phone.TYPE_HOME, null),
            "phone_v2" to listOf("02-123-4567", ContactsContract.CommonDataKinds.Phone.TYPE_CUSTOM, "사무실"),
            "email_v2" to listOf("kim@example.com", 2, null),
        )
        phone.person(8, "번호 없음", "name" to listOf("번호 없음"))
        val (kim, other) = readContacts(app)
        assertEquals(listOf("김철수", "철이", "한빛상사", "대리"), listOf(kim.name, kim.nickname, kim.company, kim.title))
        assertEquals(listOf("010-1234-5678", "02-123-4567"), kim.phones.map { it.number })
        assertEquals("사무실", kim.phones.last().label)
        assertEquals(listOf("kim@example.com"), kim.emails)
        assertEquals(PhoneContact("번호 없음"), other)
        assertTrue(phone.where, "?, ?, ?, ?, ?" in phone.where!!)
    }
}
