package com.openpickle.app.ui

internal object RevCases {
    private fun table(vararg rows: String) = rows.joinToString("\n")
    val wide = "넓은 표입니다.\n\n" + table(
        "| 상품 이름 | 판매하는 곳 | 가격과 배송비 | 도착 예정 | 비고 |", "|---|---|---|---|---|",
        "| 무선이어폰프로맥스울트라 | 공식온라인스토어 | 1,234,567,890원 | 2026-12-31(목요일) | 재고많음무료반품 |",
        "| 충전기 | 동네가게 | 9,900원 | 내일 | 현금 |",
    ) + "\n\n넓은 표 끝입니다."
    val replies = linkedMapOf(
        "table-only" to table("| 받는 분 | 도착 |", "|---|---|", "| 김** | 12월 29일 |", "| 이**님 | 12월 31일 |"),
        "quote-first" to "> 원문입니다.\n> 둘째 줄\n\n답입니다.",
        "quote-only" to "> 원문만 있습니다.",
        "code-only" to "```kotlin\nval a = 1\nval b = 2\n```",
        "code-span-only" to "`adb devices`",
        "link-only" to "[홈페이지](https://example.com/gym)",
        "bare-link-only" to "https://example.com/gym",
        "heading-only" to "## 제목만",
        "rule-only" to "---",
        "blank-cells" to table("| 이름 | 전화 | 비고 |", "|---|---|---|", "| 가나 | | |", "| | 010 | |", "| | | 끝칸 |"),
        "blank-row" to table("| 이름 | 전화 |", "|---|---|", "| | |", "| 가나 | 010 |"),
        "blank-title" to table("| | 월요일 |", "|---|---|", "| 오전 | 회의 |"),
        "fewer-and-more" to table("| 하나 | 둘 | 셋 |", "|---|---|---|", "| 가가 |", "| 나나 | 다다 | 라라 | 마마 | 바바 |", "사사 | 아아"),
        "one-column" to table("| 이름 |", "|---|", "| 가나 |", "| 다라 | 마바 |"),
        "table-then-prose" to "앞글입니다.\n" + table("| 이름 | 시각 |", "|---|---|", "| 가나 | 열시 |") + "\n뒷글입니다.",
        "two-tables" to table("| 이름 | 시각 |", "|---|---|", "| 가나 | 열시 |") + "\n\n" + table("| 상품 | 가격 |", "|---|---|", "| 사과 | 천원 |"),
        "rule-between" to "앞글입니다.\n\n" + table("| 이름 | 시각 |", "|---|---|", "| 가나 | 열시 |") + "\n\n---\n\n뒷글입니다.",
        "link-cell" to table("| 이름 | 링크 |", "|---|---|", "| **가나** | [홈페이지](https://example.com/a) |", "| 다라 | https://example.com/b |"),
        "two-line-cell" to "앞글입니다.\n\n" + table("| 이름 | 설명 |", "|---|---|", "| 가나 | 첫줄<br>둘줄 |", "| 다라 | 짧다 |") + "\n\n뒷글입니다.",
        "long-cell" to "앞글입니다.\n\n" + table("| 이름 | 설명 |", "|---|---|", "| 가나 | 이 칸은 여러 줄로 넘어가도록 아주 길게 적은 설명이라서 화면에서는 세 줄이나 네 줄쯤 차지하게 됩니다 |", "| 다라 | 짧다 |") + "\n\n뒷글입니다.",
        "long-first" to table("| 설명 | 값 |", "|---|---|", "| 이 첫 칸은 여러 줄로 넘어가도록 아주 길게 적은 설명이라서 화면에서는 세 줄이나 네 줄쯤 차지하게 됩니다 | 짧다 |", "| 나중 | 끝값 |"),
        "wide" to wide,
        "mixed" to "두 건입니다.\n> 홍**님\n\n" + table("| 받는 분 | 도착 | 비고 |", "|---|---|---|", "| 김** | 12월 29일 | |") + "\n\n끝입니다.",
    )
    /** 표 여섯, 모두 합쳐 200줄쯤 되는 답. */
    val long = buildString {
        repeat(6) { t ->
            append("## ${t + 1}번째 표\n\n아래는 **${t + 1}번째** 표입니다. 자세한 것은 [안내](https://example.com/$t)에 있습니다.\n\n| 번호 | 상품 이름 | 가격 | 도착 |\n|---|---|---|---|\n")
            repeat(26) { r -> append("| $t-$r | 상품 이름 $r 조금 길게 적은 것 | ${(r + 1) * 1100}원 | 12월 ${r % 28 + 1}일 |\n") }
            append("\n- 첫째 설명입니다.\n- 둘째 설명입니다.\n\n")
        }
        append("긴 답 끝입니다.")
    }
}
