package com.openpickle.app.data

import com.openpickle.app.data.RuntimeApiClient.JobDto
import java.io.IOException

/** 맡긴 일의 목록이나, 읽지 못한 까닭. */
internal sealed interface JobListState {
    data class Available(val items: List<JobDto>) : JobListState

    /** 목록이 없던 때의 서버다. */
    data object Unsupported : JobListState
    data object SignInRequired : JobListState
    data object Unavailable : JobListState
}

internal suspend fun RuntimeApiClient.readJobs(): JobListState = try {
    JobListState.Available(listJobs().items)
} catch (error: Exception) {
    if (error !is IOException && error !is IllegalArgumentException) throw error
    when ((error as? RuntimeHttpException)?.status) {
        404 -> JobListState.Unsupported
        401 -> JobListState.SignInRequired
        else -> JobListState.Unavailable
    }
}
