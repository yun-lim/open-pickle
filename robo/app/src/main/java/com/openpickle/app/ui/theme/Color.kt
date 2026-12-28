package com.openpickle.app.ui.theme

import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

// ── Light · Monochrome, one signal ──────────────────────────────
val Canvas        = Color(0xFFFFFFFF)
val SurfaceSubtle = Color(0xFFF6F6F7)   // 거절/취소/닫기 버튼, 안내 스트립
val UserBubble    = Color(0xFFF2F2F4)   // 사용자 말풍선 필
val Ink           = Color(0xFF111113)
val InkSecondary  = Color(0xFF6E6E73)
val InkTertiary   = Color(0xFF71717A)   // #F6F6F7 위에서는 쓰지 않음 (4.47)
val Hairline      = Color(0xFFE8E8EC)
val HairlineSoft  = Color(0xFFF1F1F4)
val Cta           = Color(0xFF111113)
val OnCta         = Color(0xFFFFFFFF)
val Success       = Color(0xFF1F9D55)   // 점 전용
val Danger        = Color(0xFFC93B2B)   // HIGH · 실패 · 거절 · 볼트 오류
val Warning       = Color(0xFF9A5B00)   // MEDIUM · 재연결 · 전송 미확인
val Minor         = Color(0xFFA1A1A6)   // 장식 전용 (구분자·꺼짐 점·chevron)

// ── Dark ────────────────────────────────────────────────────────
val DarkCanvas       = Color(0xFF0C0C0E)
val DarkCard         = Color(0xFF161618)
val DarkSubtle       = Color(0xFF1E1E22)  // 말풍선 · 거절 버튼
val DarkHairline     = Color(0xFF26262A)
val DarkHairlineSoft = Color(0xFF1E1E22)
val DarkInk          = Color(0xFFF5F5F7)
val DarkInkSecondary = Color(0xFF9C9CA4)
val DarkInkTertiary  = Color(0xFF85858D)
val DarkCta          = Color(0xFFF5F5F7)
val DarkOnCta        = Color(0xFF111113)
val DarkSendOff      = Color(0xFF2A2A2F)
val DarkSuccess      = Color(0xFF30D158)
val DarkDanger       = Color(0xFFF06A5E)
val DarkWarning      = Color(0xFFE0A24A)
val DarkMinor        = Color(0xFF5E5E66)

/** M3 ColorScheme에 없는 v3 확장 역할 */
@Immutable
data class OpenPickleColors(
    val surfaceSubtle: Color, val userBubble: Color, val hairline: Color, val hairlineSoft: Color,
    val inkTertiary: Color, val success: Color, val warning: Color, val minor: Color,
    val cta: Color, val onCta: Color, val sendOff: Color, val card: Color, val sheetHandle: Color,
)
val LightExtras = OpenPickleColors(
    surfaceSubtle = SurfaceSubtle, userBubble = UserBubble, hairline = Hairline, hairlineSoft = HairlineSoft,
    inkTertiary = InkTertiary, success = Success, warning = Warning, minor = Minor,
    cta = Cta, onCta = OnCta, sendOff = SurfaceSubtle, card = Canvas, sheetHandle = Color(0xFFD6D6DB),
)
val DarkExtras = OpenPickleColors(
    surfaceSubtle = DarkSubtle, userBubble = DarkSubtle, hairline = DarkHairline, hairlineSoft = DarkHairlineSoft,
    inkTertiary = DarkInkTertiary, success = DarkSuccess, warning = DarkWarning, minor = DarkMinor,
    cta = DarkCta, onCta = DarkOnCta, sendOff = DarkSendOff, card = DarkCard, sheetHandle = Color(0xFF3A3A40),
)
val LocalOpenPickleColors = staticCompositionLocalOf { LightExtras }

val LightColors = lightColorScheme(
    primary = Cta, onPrimary = OnCta,
    primaryContainer = SurfaceSubtle, onPrimaryContainer = Ink,
    secondary = InkSecondary, onSecondary = Canvas,
    secondaryContainer = SurfaceSubtle, onSecondaryContainer = Ink,
    tertiary = InkSecondary, onTertiary = Canvas,
    error = Danger, onError = Canvas,
    errorContainer = SurfaceSubtle, onErrorContainer = Danger,   // v3: 의미색 배경 없음
    background = Canvas, onBackground = Ink,
    surface = Canvas, onSurface = Ink,
    surfaceVariant = SurfaceSubtle, onSurfaceVariant = InkSecondary,
    surfaceTint = Canvas,
    outline = Hairline, outlineVariant = Hairline,
    scrim = Color(0x73000000),
    surfaceBright = Canvas,
    surfaceContainerLowest = Canvas, surfaceContainerLow = Canvas,
    surfaceContainer = SurfaceSubtle, surfaceContainerHigh = SurfaceSubtle,
    surfaceContainerHighest = SurfaceSubtle,
    inverseSurface = Ink, inverseOnSurface = Canvas,
)

val DarkColors = darkColorScheme(
    primary = DarkCta, onPrimary = DarkOnCta,
    primaryContainer = DarkSubtle, onPrimaryContainer = DarkInk,
    secondary = DarkInkSecondary, onSecondary = DarkCanvas,
    secondaryContainer = DarkSubtle, onSecondaryContainer = DarkInk,
    tertiary = DarkInkSecondary, onTertiary = DarkCanvas,
    error = DarkDanger, onError = DarkCanvas,
    errorContainer = DarkSubtle, onErrorContainer = DarkDanger,
    background = DarkCanvas, onBackground = DarkInk,
    surface = DarkCanvas, onSurface = DarkInk,
    surfaceVariant = DarkCard, onSurfaceVariant = DarkInkSecondary,
    surfaceTint = DarkCanvas,
    outline = DarkHairline, outlineVariant = DarkHairline,
    scrim = Color(0x8C000000),
    surfaceBright = DarkCard,
    surfaceContainerLowest = DarkCanvas, surfaceContainerLow = DarkCard,
    surfaceContainer = DarkCard, surfaceContainerHigh = DarkSubtle,
    surfaceContainerHighest = DarkSubtle,
    inverseSurface = DarkInk, inverseOnSurface = DarkCanvas,
)
