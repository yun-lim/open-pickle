package com.openpickle.app.data

import android.content.Context
import android.provider.ContactsContract.CommonDataKinds.Email
import android.provider.ContactsContract.CommonDataKinds.Nickname
import android.provider.ContactsContract.CommonDataKinds.Organization
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.ContactsContract.CommonDataKinds.StructuredName
import android.provider.ContactsContract.Data
import java.io.IOException
import java.text.Normalizer
import java.util.Locale

private const val MAX_NUMBERS = 10

/** 폰의 연락처 모두. 메모, 주소, 사진은 읽지 않는다. */
internal fun readContacts(context: Context): List<PhoneContact> {
    class Saved(val name: String) {
        val nicknames = linkedSetOf<String>()
        val companies = linkedSetOf<String>()
        val titles = linkedSetOf<String>()
        val phones = mutableListOf<PhoneNumber>()
        val emails = linkedSetOf<String>()
    }

    val people = linkedMapOf<Long, Saved>()
    val kinds = arrayOf(
        StructuredName.CONTENT_ITEM_TYPE, Nickname.CONTENT_ITEM_TYPE, Organization.CONTENT_ITEM_TYPE,
        Phone.CONTENT_ITEM_TYPE, Email.CONTENT_ITEM_TYPE,
    )
    val cursor = context.contentResolver.query(
        Data.CONTENT_URI,
        arrayOf(Data.CONTACT_ID, Data.DISPLAY_NAME_PRIMARY, Data.MIMETYPE, Data.DATA1, Data.DATA2, Data.DATA3, Data.DATA4),
        "${Data.MIMETYPE} IN (${kinds.joinToString { "?" }})",
        kinds,
        null,
    ) ?: throw IOException("연락처를 읽지 못했습니다")
    cursor.use {
        while (it.moveToNext()) {
            fun text(column: Int) = it.getString(column).orEmpty().trim().take(PHONE_TEXT_MAX)
            val one = people.getOrPut(it.getLong(0)) { Saved(text(1)) }
            val value = text(3)
            when (it.getString(2)) {
                Nickname.CONTENT_ITEM_TYPE -> one.nicknames += value
                Organization.CONTENT_ITEM_TYPE -> {
                    one.companies += value
                    one.titles += text(6)
                }
                Phone.CONTENT_ITEM_TYPE -> if (value.isNotEmpty()) {
                    one.phones += PhoneNumber(value, Phone.getTypeLabel(context.resources, it.getInt(4), text(5)).toString())
                }
                Email.CONTENT_ITEM_TYPE -> if (value.isNotEmpty()) one.emails += value
            }
        }
    }
    fun joined(texts: Set<String>) = texts.filter { it.isNotEmpty() }.joinToString(", ").take(PHONE_TEXT_MAX)
    return people.values.map { one ->
        PhoneContact(
            name = one.name,
            nickname = joined(one.nicknames),
            company = joined(one.companies),
            title = joined(one.titles),
            phones = one.phones.distinctBy { digits(it.number) }.take(MAX_NUMBERS),
            emails = one.emails.take(MAX_NUMBERS),
        )
    }
}

/** [names] 가운데 하나라도 맞는 사람. 이름이 똑같은 사람부터고, 같은 사람을 두 번 저장한 것은 하나로 본다. */
internal fun List<PhoneContact>.matching(names: List<String>): List<PhoneContact> {
    val wanted = names.map(::WantedPerson)
    return mapNotNull { one -> wanted.mapNotNull { it.rank(one) }.minOrNull()?.let { one to it } }
        .sortedWith(compareBy({ it.second }, { it.first.name }))
        .map { it.first }
        .distinctBy { one -> plain(one.name) to one.phones.map { digits(it.number) }.toSet() }
}

private class WantedPerson(name: String) {
    private val whole = plain(name)
    private val bare = withoutHonorific(whole)
    private val words = words(name).map(::withoutHonorific)
    private val number = digits(name).takeIf { it.length >= MIN_DIGITS && whole.none(Char::isLetter) }

    /** 작을수록 잘 맞는다. 맞지 않으면 null 이다. */
    fun rank(one: PhoneContact): Int? {
        val name = plain(one.name)
        val nickname = plain(one.nickname)
        return when {
            number != null && one.phones.any { number in digits(it.number) } -> 0
            whole.isEmpty() -> null
            one.emails.any { plain(it) == whole } -> 0
            whole == name || whole == nickname || bare == name || bare == nickname -> 0
            // "맘" 으로 "맘스터치" 를 찾지 않는다.
            bare.length == 1 -> if (bare in words(one.name) + words(one.nickname)) 1 else null
            bare in name || bare in nickname || bare.isCalled(one) -> 1
            words.size > 1 && words.all { it.fits(one) } -> 2
            bare in plain(one.company) || bare in plain(one.title) -> 3
            else -> null
        }
    }

    private fun String.fits(one: PhoneContact): Boolean =
        if (length == 1) {
            words(one.name).any { it.startsWith(this) }
        } else {
            listOf(one.name, one.nickname, one.company, one.title).any { this in plain(it) } || isCalled(one)
        }

    /** "김대리" 처럼 성이나 이름에 직함을 붙인 말인지. 직함은 이름이나 회사 칸에 적어 두기도 한다. */
    private fun String.isCalled(one: PhoneContact): Boolean {
        val names = words(one.name)
        val beside = (words(one.company) + names.drop(1)).map(::withoutHonorific)
        return (1..length - 2).any { at ->
            val person = take(at)
            val title = drop(at)
            val named = names.any { it.startsWith(person) }
            // "김책임" 은 직함이 '책임연구원' 인 김 씨이기도 하다.
            (named && (title in beside || words(one.title).any { it.startsWith(title) })) ||
                names.any { it.length > length && it.startsWith(person) && it.endsWith(title) }
        }
    }

    private companion object {
        const val MIN_DIGITS = 4
    }
}

private fun withoutHonorific(name: String): String =
    name.removeSuffix("님").removeSuffix("씨").takeIf { it.length > 1 } ?: name

private fun composed(text: String) = Normalizer.normalize(text, Normalizer.Form.NFC).lowercase(Locale.ROOT)

/** 띄어쓰기, 기호, 이모지를 뺀 글. */
internal fun plain(text: String): String = composed(text).filter(Char::isLetterOrDigit)

internal fun words(text: String): List<String> =
    composed(text).split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }

/** 숫자만. +82 10 은 010 으로 본다. */
private fun digits(number: String): String {
    val all = number.filter(Char::isDigit)
    return if (number.trim().startsWith("+82")) "0" + all.drop(2).trimStart('0') else all
}
