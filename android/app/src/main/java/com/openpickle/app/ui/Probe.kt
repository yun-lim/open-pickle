package com.openpickle.app.ui

internal object Probe {
    private val began = System.nanoTime()
    val lines = java.util.concurrent.CopyOnWriteArrayList<String>()
    fun note(what: String) { lines += "${(System.nanoTime() - began) / 1_000} $what [${Thread.currentThread().name.take(12)}]" }
}
