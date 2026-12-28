package com.openpickle.app.ui

import android.graphics.Rect
import android.os.Bundle
import android.util.Log
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme

private const val ANSWER = "문자 두 건입니다.\n\n## 온 문자\n> 홍**님, 예약이 확인됐습니다.\n\n| 받는 분 | 도착 |\n|---|---|\n| 김** | 12월 29일 |\n| 이**님 | 12월 31일 |\n\n[홈페이지](https://example.com/)에서 다시 확인하세요."

class ReadingActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = object : FrameLayout(this) {
            override fun onRequestSendAccessibilityEvent(child: View, event: AccessibilityEvent): Boolean {
                if (event.eventType == AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUSED) {
                    val compose = (child as ViewGroup).getChildAt(0)
                    val node = compose.accessibilityNodeProvider?.findFocus(AccessibilityNodeInfo.FOCUS_ACCESSIBILITY)
                    val at = Rect().also { node?.getBoundsInScreen(it) }
                    Log.i("READING", "FOCUS y=${at.top}..${at.bottom} desc=${node?.contentDescription} text=${node?.text?.toString()?.replace("\n", "⏎")} actions=${node?.actionList?.mapNotNull { it.label }}")
                }
                return super.onRequestSendAccessibilityEvent(child, event)
            }
        }
        root.addView(ComposeView(this).apply {
            setContent {
                OpenPickleTheme {
                    Surface(Modifier.fillMaxSize()) {
                        Column(Modifier.systemBarsPadding().padding(20.dp)) {
                            Text("처음")
                            BubbleRow(ChatBubble("a", false, ANSWER), quote = Quote("q", "문자 뭐라고 왔어?"), onReply = { Log.i("READING", "REPLY") })
                            Text("마지막")
                        }
                    }
                }
            }
        })
        setContentView(root)
    }
}
