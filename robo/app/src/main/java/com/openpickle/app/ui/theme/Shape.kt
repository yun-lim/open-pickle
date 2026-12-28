package com.openpickle.app.ui.theme

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Shapes
import androidx.compose.ui.unit.dp

val OpenPickleShapes = Shapes(
    extraSmall  = RoundedCornerShape(10.dp),  // 힌트 스트립·작은 블록
    small       = RoundedCornerShape(10.dp),  // 스켈레톤
    medium      = RoundedCornerShape(12.dp),  // 버튼·입력 필드
    large       = RoundedCornerShape(18.dp),  // 승인 카드·사용자 말풍선
    extraLarge  = RoundedCornerShape(26.dp),  // ModalBottomSheet 상단
)
val ComposerShape = RoundedCornerShape(28.dp)
val ComposerMultilineShape = RoundedCornerShape(24.dp)
