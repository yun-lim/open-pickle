package com.openpickle.app.ui

/**
 * 승인이 끝난 뒤 맨 아래로 따라갈지 정한다.
 *
 * 승인이 도착하면 카드를 보여 주려고 목록을 맨 위로 옮긴다. 승인이 끝났을 때 사용자가
 * 카드를 두고 지난 글을 읽고 있으면([cardVisible] 이 거짓) 읽던 자리를 지켜야 한다.
 * 승인 전에 이미 아래를 따라가고 있었더라도 마찬가지다. 만료되거나 다른 기기에서 처리된
 * 승인이 읽던 글을 끌어내리면 안 된다.
 */
internal fun resumeFollowing(followBeforeApproval: Boolean, cardVisible: Boolean): Boolean =
    followBeforeApproval && cardVisible
