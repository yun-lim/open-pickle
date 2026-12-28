package com.openpickle.app.ui.theme

import androidx.compose.material3.Typography
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.intl.LocaleList
import androidx.compose.ui.text.style.LineBreak
import androidx.compose.ui.unit.sp

/** 한국어를 음절 중간이 아니라 어절 단위로 줄바꿈한다. 기기 언어가 한국어가 아니어도 같게 한다. */
private val Korean = LocaleList("ko-KR")
private val WordLineBreak = LineBreak.Simple.copy(wordBreak = LineBreak.WordBreak.Phrase)

val OpenPickleTypography = Typography(
    titleLarge  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 20.sp, lineHeight = 28.sp, letterSpacing = (-0.1).sp),
    titleMedium = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 17.sp, lineHeight = 24.sp, letterSpacing = (-0.1).sp),
    titleSmall  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp, lineHeight = 24.sp, letterSpacing = (-0.1).sp),
    bodyLarge   = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 16.sp, lineHeight = 25.sp, lineBreak = WordLineBreak, localeList = Korean),                       // ≈1.55
    bodyMedium  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 14.sp, lineHeight = 20.sp, lineBreak = WordLineBreak, localeList = Korean),
    bodySmall   = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 12.sp, lineHeight = 16.sp, lineBreak = WordLineBreak, localeList = Korean),
    labelLarge  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp, lineHeight = 20.sp),
    labelMedium = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Medium,
        fontSize = 12.sp, lineHeight = 16.sp),
    labelSmall  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Medium,
        fontSize = 12.sp, lineHeight = 16.sp, letterSpacing = 0.2.sp),
)
val ChatUserStyle = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
    fontSize = 15.sp, lineHeight = 22.sp, lineBreak = WordLineBreak, localeList = Korean)
val MonoStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp)
val MonoCodeSpan = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 14.sp, lineHeight = 25.sp)

/** 카운트다운과 시각은 자릿수 폭이 흔들리지 않게 표시한다. */
fun TextStyle.tabular(): TextStyle = copy(fontFeatureSettings = "tnum")
