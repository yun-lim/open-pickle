package com.openpickle.app.ui

internal object Probe {
    @Volatile var composing = java.util.concurrent.CountDownLatch(1)
    fun note(what: String) = println("TRACE ${System.nanoTime() / 1_000_000 % 1_000_000} $what [${Thread.currentThread().name}]")
    fun first(sheet: String) { note("$sheet 첫 그림 시작"); composing.countDown(); Thread.sleep(80); note("$sheet 첫 그림 끝") }
}
