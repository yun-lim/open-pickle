package com.openpickle.app.ui

import android.content.ClipboardManager
import android.os.Bundle
import android.util.Log
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme

private val ANSWERS = mapOf(
    "table" to "앞글입니다.\n\n| 받는 분 | 도착 |\n|---|---|\n| 김** | 12월 29일 |\n| 이**님 | 12월 31일 |\n\n뒷글입니다.",
    "long" to "| 이름 | 설명 |\n|---|---|\n| 가나 | 아주 길어서 두 줄로 접히는 설명이 이 칸에 들어 있고 끝까지 읽어야 합니다 |\n| 다라 | 짧음 |\n\n뒷글입니다.",
    "last" to "앞글입니다.\n\n| 받는 분 | 도착 |\n|---|---|\n| 김** | 12월 29일 |\n| 이**님 | 12월 31일 |",
)

class SelectActivity : ComponentActivity() {
    private fun View.compose(): ViewRootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val answer = ANSWERS.getValue(intent.getStringExtra("answer") ?: "table")
        getSystemService(ClipboardManager::class.java).run {
            addPrimaryClipChangedListener { Log.i("SELECT", "COPIED " + primaryClip?.getItemAt(0)?.text.toString().replace("\n", "⏎").replace("\t", "⇥")) }
        }
        setContent {
            OpenPickleTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.systemBarsPadding().padding(horizontal = 20.dp, vertical = 160.dp)) {
                        BubbleRow(ChatBubble("a", false, answer), onReply = {})
                    }
                }
            }
        }
        window.decorView.postDelayed({
            window.decorView.compose()!!.semanticsOwner.getAllSemanticsNodes(mergingEnabled = false).forEach { node ->
                node.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.let {
                    val at = node.boundsInWindow
                    Log.i("SELECT", "POS ${at.left.toInt()} ${at.top.toInt()} ${at.right.toInt()} ${at.bottom.toInt()} ${it.text.replace("\n", "⏎")}")
                }
            }
        }, 3000)
    }
}
