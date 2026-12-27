package com.openpickle.app.machub

// 승인 카드의 설명은 모두 이 표에서 나온다. 요청에 실려 온 글을 설명 문장으로 쓰지 않는다.

internal const val MENU_HEADLINE = "앱 메뉴 명령 실행"
internal const val MCP_HEADLINE = "MCP 도구 실행"
internal const val AGENT_HEADLINE = "터미널 일 맡기기"

internal val ACTION_HEADLINE = mapOf(
    "ax_press" to "화면 요소 누르기",
    "ax_set_value" to "입력칸에 글 넣기",
    "ax_focus_keys" to "키 입력 보내기",
    "ax_focus_type" to "글 입력하기",
    "vm_ax_press" to "가상 머신에서 요소 누르기",
    "vm_type" to "가상 머신에 글 입력하기",
    "vm_keys" to "가상 머신에 키 입력 보내기",
    "vm_click" to "가상 머신 화면 클릭하기",
    "vm_scroll" to "가상 머신 화면 스크롤하기",
    "vm_open_url" to "가상 머신에서 주소 열기",
    "vm_launch_app" to "가상 머신에서 앱 실행하기",
    "shell" to "셸 명령 실행하기",
    "clipboard_paste" to "클립보드 내용 붙여넣기",
    "file_export" to "파일 내보내기",
    "open_url" to "이 주소 열기",
    "phone_tap" to "서브폰 화면 누르기",
    "phone_type" to "서브폰에 글 입력하기",
    "phone_swipe" to "서브폰 화면 밀기",
    "phone_launch_app" to "서브폰에서 앱 실행하기",
)

internal val SURFACE_LABEL = mapOf(
    "host" to "이 맥",
    "vm" to "맥 안의 가상 머신",
    "android" to "서브폰(안드로이드)",
    "ios_mirror" to "아이폰 미러링",
)

internal val SINK_REASON_TEXT = mapOf(
    "secure_text_field" to "비밀번호 같은 보안 입력칸입니다",
    "financial_bundle" to "금융 앱입니다",
    "financial_domain" to "금융 사이트입니다",
    "auth_domain" to "로그인·인증 사이트입니다",
    "messenger_send" to "메신저로 메시지를 보냅니다",
    "mail_send" to "메일을 보냅니다",
    "sns_post" to "SNS에 글을 올립니다",
    "tainted_external_send" to "외부에서 읽은 내용이 섞인 상태에서 밖으로 내보냅니다",
    "tainted_clipboard_paste" to "외부에서 읽은 내용이 섞인 상태에서 붙여넣습니다",
    "tainted_file_export" to "외부에서 읽은 내용이 섞인 상태에서 파일을 내보냅니다",
    "shell_outside_sandbox" to "허용된 폴더 밖에서 명령을 실행합니다",
    "session_budget_exceeded" to "이번 작업의 자동 실행 한도를 넘었습니다",
    "dangerous_label" to "삭제·결제 같은 위험한 동작으로 보이는 버튼입니다",
    "sensitive_system_app" to "시스템 설정 같은 민감한 앱입니다",
    "unclassified" to "안전한 동작으로 분류되지 않았습니다",
    "mcp_network_tool" to "네트워크에 닿을 수 있는 MCP 도구입니다",
)

internal val TAINT_SOURCE_TEXT = mapOf(
    "web_frame" to "웹 페이지 화면",
    "web_text" to "웹 페이지 글",
    "foreign_message" to "남이 보낸 메시지",
    "unverified_document" to "확인 안 된 문서",
    "ocr_external" to "화면에서 읽어 낸 글",
    "delegated_remote" to "원격 도구의 응답",
    "vm_guest" to "가상 머신 안의 내용",
    "mcp_result" to "MCP 도구가 돌려준 내용",
    "external_agent" to "외부 에이전트가 보낸 내용",
)

internal val MODIFIER_TEXT = mapOf("cmd" to "Cmd", "shift" to "Shift", "opt" to "Option", "ctrl" to "Control")
internal val SWIPE_DIRECTION_TEXT = mapOf("up" to "위로", "down" to "아래로", "left" to "왼쪽으로", "right" to "오른쪽으로")
internal val AGENT_ENGINE_TEXT = mapOf("codex" to "Codex — 이 폴더와 임시 폴더에만 쓰기, 명령의 네트워크 차단")
internal val MCP_ISOLATION_TEXT = mapOf(
    "seatbelt" to "격리됨 — 네트워크 없음, 지정한 폴더만",
    "vm_offline" to "가상 맥 안 — 네트워크 없음",
    "net" to "네트워크 사용 — 바깥 서버와 주고받을 수 있음",
)

/** 번들 id → 앱 이름. 표에 없으면 이름을 지어내지 않고 번들 id 만 보여 준다. */
internal val MAC_APP_NAMES = mapOf(
    "com.google.Chrome" to "Chrome",
    "com.apple.Safari" to "Safari",
    "com.apple.mail" to "Mail",
    "com.apple.MobileSMS" to "메시지",
    "com.apple.finder" to "Finder",
    "com.apple.Terminal" to "터미널",
    "com.apple.Notes" to "메모",
    "com.apple.systempreferences" to "시스템 설정",
    "com.apple.iCal" to "캘린더",
    "com.tinyspeck.slackmacgap" to "Slack",
    "com.kakao.KakaoTalkMac" to "카카오톡",
    "com.microsoft.VSCode" to "Visual Studio Code",
    "com.microsoft.Outlook" to "Outlook",
    "org.mozilla.firefox" to "Firefox",
    "com.hnc.Discord" to "Discord",
    "ru.keepcoder.Telegram" to "Telegram",
    "notion.id" to "Notion",
)

internal val CANCEL_REASON_TEXT = mapOf(
    "epoch_changed" to "새 지시가 들어와 이전 작업이 멈췄습니다",
    "lease_expired" to "작업 시간이 끝났습니다",
    "target_gone" to "대상이 화면에서 사라졌습니다",
    "navigation_mismatch" to "열려는 주소가 달라졌습니다",
    "interrupted" to "사용자가 중단했습니다",
    "revoked_key" to "이 기기의 연결이 해제됐습니다",
)

internal val ENROLL_REJECT_TEXT = mapOf(
    "no_ceremony" to "맥에서 [폰 추가]가 열려 있지 않습니다. 맥에서 다시 시작하세요.",
    "ceremony_expired" to "QR 유효 시간이 지났습니다. 맥에서 새 QR을 띄우세요.",
    "bind_mismatch" to "QR 정보가 맞지 않습니다. 맥에서 새 QR을 띄워 다시 찍으세요.",
    "too_many_attempts" to "시도가 너무 많아 취소됐습니다. 맥에서 새 QR을 띄우세요.",
    "duplicate_use" to "같은 QR이 두 번 쓰여 취소됐습니다. 다른 사람이 QR을 찍었을 수 있습니다.",
    "bad_statement" to "등록 정보 형식이 맞지 않습니다.",
    "executor_mismatch" to "이 QR은 다른 맥의 것입니다.",
    "origin_mismatch" to "주소가 맥이 아는 주소와 다릅니다.",
    "bad_proof" to "키 확인에 실패했습니다. 처음부터 다시 해 주세요.",
    "revoked_key" to "해제된 키는 다시 등록할 수 없습니다. 처음부터 다시 해 주세요.",
    "device_limit" to "등록할 수 있는 기기 수를 넘었습니다. 맥에서 안 쓰는 기기를 해제하세요.",
    "user_declined" to "맥에서 등록을 취소했습니다.",
    "unsupported" to "이 맥은 이 등록 방식을 지원하지 않습니다.",
)
