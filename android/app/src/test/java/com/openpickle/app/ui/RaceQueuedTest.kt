package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.semantics.SemanticsActions
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.RuleClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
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

/** 규칙 시트에서 보고, 켜고 끄고, 고치고, 지우는 일. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(androidx.compose.ui.test.ExperimentalTestApi::class)
class RaceQueuedTest {
    private val compose = createAndroidComposeRule<ComponentActivity>(kotlinx.coroutines.test.StandardTestDispatcher())

    /** 시험에서만 쓰는 빈 화면이다. 앱의 manifest 에 넣지 않으려고 여기서 알린다. */
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private val saved = CopyOnWriteArrayList(listOf(rule("r1", "답은 세 줄 안으로", "앞으로 짧게 답해 줘", true), rule("r2", "존댓말로 답하기", "", false)))
    private val writes = CopyOnWriteArrayList<String>()
    @Volatile private var late = 0L
    @Volatile private var refusal: Pair<Int, String>? = null
    @Volatile private var checking: CountDownLatch? = null

    private fun rule(id: String, instruction: String, said: String, enabled: Boolean) = JsonObject(
        mapOf(
            "id" to JsonPrimitive(id), "instruction" to JsonPrimitive(instruction),
            "said" to JsonPrimitive(said), "enabled" to JsonPrimitive(enabled),
        ),
    )

    private fun answer(method: String, id: String, body: String): Pair<Int, String> {
        if (method == "GET") return 200 to """{"items":$saved}"""
        writes += "$method $id $body".trim()
        checking?.await(20, TimeUnit.SECONDS)
        refusal?.let { return it.first to """{"error":{"message":"${it.second}"}}""" }
        val at = saved.indexOfFirst { it.getValue("id").jsonPrimitive.content == id }
        if (at < 0) return 404 to """{"error":{"message":"rule not found"}}"""
        if (method == "DELETE") return (204 to "").also { saved.removeAt(at) }
        saved[at] = JsonObject(saved[at] + Json.parseToJsonElement(body).jsonObject)
        return 200 to saved[at].toString()
    }

    private fun open() {
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            Probe.note("asked"); val until = System.nanoTime() + late * 1_000L; while (System.nanoTime() < until) Thread.onSpinWait()
            val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
            val (code, text) = answer(request.method, request.url.pathSegments.last(), sent)
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }.build()
        val client = RuleClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        Probe.lines.clear(); Probe.note("open"); compose.setContent { OpenPickleTheme { RuleSheet(client, {}, {}) } }; Probe.note("opened")
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    private fun press(label: String) =
        compose.onNode((hasText(label) or hasContentDescription(label)) and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)

    private fun write(text: String) = compose.onNode(hasSetTextAction()).performTextReplacement(text)

    private fun once(at: Int) {
        late = at * (System.getenv("STEP") ?: "100").toLong()
        open()
        try {
            compose.waitUntil("list", 3_000) { has("존댓말로 답하기") }
        } catch (e: androidx.compose.ui.test.ComposeTimeoutException) {
            println("RACE lost ${javaClass.simpleName} late=$late " + Probe.lines.joinToString(" / "))
            throw e
        }
        if (at % 40 == 0) println("RACE ok ${javaClass.simpleName} late=$late " + Probe.lines.joinToString(" / "))
    }

    @Test fun t000() = once(0)
    @Test fun t001() = once(1)
    @Test fun t002() = once(2)
    @Test fun t003() = once(3)
    @Test fun t004() = once(4)
    @Test fun t005() = once(5)
    @Test fun t006() = once(6)
    @Test fun t007() = once(7)
    @Test fun t008() = once(8)
    @Test fun t009() = once(9)
    @Test fun t010() = once(10)
    @Test fun t011() = once(11)
    @Test fun t012() = once(12)
    @Test fun t013() = once(13)
    @Test fun t014() = once(14)
    @Test fun t015() = once(15)
    @Test fun t016() = once(16)
    @Test fun t017() = once(17)
    @Test fun t018() = once(18)
    @Test fun t019() = once(19)
    @Test fun t020() = once(20)
    @Test fun t021() = once(21)
    @Test fun t022() = once(22)
    @Test fun t023() = once(23)
    @Test fun t024() = once(24)
    @Test fun t025() = once(25)
    @Test fun t026() = once(26)
    @Test fun t027() = once(27)
    @Test fun t028() = once(28)
    @Test fun t029() = once(29)
    @Test fun t030() = once(30)
    @Test fun t031() = once(31)
    @Test fun t032() = once(32)
    @Test fun t033() = once(33)
    @Test fun t034() = once(34)
    @Test fun t035() = once(35)
    @Test fun t036() = once(36)
    @Test fun t037() = once(37)
    @Test fun t038() = once(38)
    @Test fun t039() = once(39)
    @Test fun t040() = once(40)
    @Test fun t041() = once(41)
    @Test fun t042() = once(42)
    @Test fun t043() = once(43)
    @Test fun t044() = once(44)
    @Test fun t045() = once(45)
    @Test fun t046() = once(46)
    @Test fun t047() = once(47)
    @Test fun t048() = once(48)
    @Test fun t049() = once(49)
    @Test fun t050() = once(50)
    @Test fun t051() = once(51)
    @Test fun t052() = once(52)
    @Test fun t053() = once(53)
    @Test fun t054() = once(54)
    @Test fun t055() = once(55)
    @Test fun t056() = once(56)
    @Test fun t057() = once(57)
    @Test fun t058() = once(58)
    @Test fun t059() = once(59)
    @Test fun t060() = once(60)
    @Test fun t061() = once(61)
    @Test fun t062() = once(62)
    @Test fun t063() = once(63)
    @Test fun t064() = once(64)
    @Test fun t065() = once(65)
    @Test fun t066() = once(66)
    @Test fun t067() = once(67)
    @Test fun t068() = once(68)
    @Test fun t069() = once(69)
    @Test fun t070() = once(70)
    @Test fun t071() = once(71)
    @Test fun t072() = once(72)
    @Test fun t073() = once(73)
    @Test fun t074() = once(74)
    @Test fun t075() = once(75)
    @Test fun t076() = once(76)
    @Test fun t077() = once(77)
    @Test fun t078() = once(78)
    @Test fun t079() = once(79)
    @Test fun t080() = once(80)
    @Test fun t081() = once(81)
    @Test fun t082() = once(82)
    @Test fun t083() = once(83)
    @Test fun t084() = once(84)
    @Test fun t085() = once(85)
    @Test fun t086() = once(86)
    @Test fun t087() = once(87)
    @Test fun t088() = once(88)
    @Test fun t089() = once(89)
    @Test fun t090() = once(90)
    @Test fun t091() = once(91)
    @Test fun t092() = once(92)
    @Test fun t093() = once(93)
    @Test fun t094() = once(94)
    @Test fun t095() = once(95)
    @Test fun t096() = once(96)
    @Test fun t097() = once(97)
    @Test fun t098() = once(98)
    @Test fun t099() = once(99)
    @Test fun t100() = once(100)
    @Test fun t101() = once(101)
    @Test fun t102() = once(102)
    @Test fun t103() = once(103)
    @Test fun t104() = once(104)
    @Test fun t105() = once(105)
    @Test fun t106() = once(106)
    @Test fun t107() = once(107)
    @Test fun t108() = once(108)
    @Test fun t109() = once(109)
    @Test fun t110() = once(110)
    @Test fun t111() = once(111)
    @Test fun t112() = once(112)
    @Test fun t113() = once(113)
    @Test fun t114() = once(114)
    @Test fun t115() = once(115)
    @Test fun t116() = once(116)
    @Test fun t117() = once(117)
    @Test fun t118() = once(118)
    @Test fun t119() = once(119)
    @Test fun t120() = once(120)
    @Test fun t121() = once(121)
    @Test fun t122() = once(122)
    @Test fun t123() = once(123)
    @Test fun t124() = once(124)
    @Test fun t125() = once(125)
    @Test fun t126() = once(126)
    @Test fun t127() = once(127)
    @Test fun t128() = once(128)
    @Test fun t129() = once(129)
    @Test fun t130() = once(130)
    @Test fun t131() = once(131)
    @Test fun t132() = once(132)
    @Test fun t133() = once(133)
    @Test fun t134() = once(134)
    @Test fun t135() = once(135)
    @Test fun t136() = once(136)
    @Test fun t137() = once(137)
    @Test fun t138() = once(138)
    @Test fun t139() = once(139)
    @Test fun t140() = once(140)
    @Test fun t141() = once(141)
    @Test fun t142() = once(142)
    @Test fun t143() = once(143)
    @Test fun t144() = once(144)
    @Test fun t145() = once(145)
    @Test fun t146() = once(146)
    @Test fun t147() = once(147)
    @Test fun t148() = once(148)
    @Test fun t149() = once(149)
    @Test fun t150() = once(150)
    @Test fun t151() = once(151)
    @Test fun t152() = once(152)
    @Test fun t153() = once(153)
    @Test fun t154() = once(154)
    @Test fun t155() = once(155)
    @Test fun t156() = once(156)
    @Test fun t157() = once(157)
    @Test fun t158() = once(158)
    @Test fun t159() = once(159)
    @Test fun t160() = once(160)
    @Test fun t161() = once(161)
    @Test fun t162() = once(162)
    @Test fun t163() = once(163)
    @Test fun t164() = once(164)
    @Test fun t165() = once(165)
    @Test fun t166() = once(166)
    @Test fun t167() = once(167)
    @Test fun t168() = once(168)
    @Test fun t169() = once(169)
    @Test fun t170() = once(170)
    @Test fun t171() = once(171)
    @Test fun t172() = once(172)
    @Test fun t173() = once(173)
    @Test fun t174() = once(174)
    @Test fun t175() = once(175)
    @Test fun t176() = once(176)
    @Test fun t177() = once(177)
    @Test fun t178() = once(178)
    @Test fun t179() = once(179)
    @Test fun t180() = once(180)
    @Test fun t181() = once(181)
    @Test fun t182() = once(182)
    @Test fun t183() = once(183)
    @Test fun t184() = once(184)
    @Test fun t185() = once(185)
    @Test fun t186() = once(186)
    @Test fun t187() = once(187)
    @Test fun t188() = once(188)
    @Test fun t189() = once(189)
    @Test fun t190() = once(190)
    @Test fun t191() = once(191)
    @Test fun t192() = once(192)
    @Test fun t193() = once(193)
    @Test fun t194() = once(194)
    @Test fun t195() = once(195)
    @Test fun t196() = once(196)
    @Test fun t197() = once(197)
    @Test fun t198() = once(198)
    @Test fun t199() = once(199)
}
