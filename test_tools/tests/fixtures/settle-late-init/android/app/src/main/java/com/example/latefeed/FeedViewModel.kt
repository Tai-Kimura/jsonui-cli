package com.example.latefeed

import okhttp3.OkHttpClient
import okhttp3.Request

class FeedData(var status: String, var offline: Boolean, var loading: Boolean)

class FeedRepository(private val baseUrl: String) {
    private val client = OkHttpClient()

    /** true when the server answered 2xx. */
    fun loadFeed(): Boolean =
        client.newCall(Request.Builder().url(baseUrl + "/feed").build()).execute().use { it.isSuccessful }
}

/**
 * Loads the feed once by itself, START_DELAY_MS after it is made, on its own thread — the same request
 * onRefresh sends. START_DELAY_MS is past the runtime's SETUP_QUIET_MS (100) and before its QUIET_MS (400).
 */
class FeedViewModel(val data: FeedData, private val repository: FeedRepository) {
    init {
        Thread {
            Thread.sleep(START_DELAY_MS)
            load()
        }.apply { isDaemon = true }.start()
    }

    fun onRefresh() {
        if (data.offline) {
            data.status = "offline"
            return
        }
        if (data.loading) return
        Thread { load() }.apply { isDaemon = true }.start()
    }

    private fun load() {
        data.loading = true
        data.status = try {
            if (repository.loadFeed()) "ready" else "failed"
        } catch (e: Exception) {
            "failed"
        }
        data.loading = false
    }

    companion object {
        const val START_DELAY_MS = 250L
    }
}
