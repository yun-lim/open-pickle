package com.openpickle.app.ui

internal object ReviewCount {
    @JvmField var body = 0
    @JvmField var table = 0
    @JvmField var bubble = 0
    fun clear() { body = 0; table = 0; bubble = 0 }
    override fun toString() = "bubble=$bubble body=$body table=$table"
}
