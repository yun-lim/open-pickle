package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import java.time.Instant
import java.time.OffsetDateTime
import java.time.format.DateTimeParseException

internal enum class ApprovalAvailability { Actionable, RefreshRequired, Expired, Submitting }

internal fun approvalAvailability(
    approval: ApprovalDto,
    synced: Boolean,
    submitting: Boolean,
    now: Instant,
): ApprovalAvailability {
    if (submitting) return ApprovalAvailability.Submitting
    val expiresAt = try {
        OffsetDateTime.parse(approval.expiresAt).toInstant()
    } catch (_: DateTimeParseException) {
        return ApprovalAvailability.RefreshRequired
    }
    return when {
        approval.status != "pending" -> ApprovalAvailability.RefreshRequired
        !now.isBefore(expiresAt) -> ApprovalAvailability.Expired
        !synced -> ApprovalAvailability.RefreshRequired
        else -> ApprovalAvailability.Actionable
    }
}
