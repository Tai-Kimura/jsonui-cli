package com.example.unittests

import com.example.verifyapp.ApiClient
import com.example.verifyapp.ApiError
import com.example.verifyapp.Session
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.fail
import org.junit.Test

class ApiClientContractTest {
    private class CountingSession : Session {
        var logouts = 0
        var upgradeNotices = 0
        override fun logout() {
            logouts += 1
        }
        override fun showUpgradeNotice() {
            upgradeNotices += 1
        }
    }

    /** POST through a server that answers [status]; the client must throw ApiError. */
    private fun postAnswered(status: Int, session: Session) {
        val server = MockWebServer()
        server.enqueue(MockResponse().setResponseCode(status))
        server.start()
        try {
            val client = ApiClient(server.url("/").toString().removeSuffix("/"), session)
            try {
                runBlocking { client.post("/members", mapOf("email" to "taro@example.com", "password" to "abc123!?wxyz")) }
                fail("expected ApiError")
            } catch (error: ApiError) {
                assertEquals(status, error.status)
            }
        } finally {
            server.shutdown()
        }
    }

    @Test fun unauthorized_logs_out() {
        val session = CountingSession()
        postAnswered(401, session)
        assertEquals(1, session.logouts)
    }

    @Test fun upgrade_required_shows_notice() {
        val session = CountingSession()
        postAnswered(426, session)
        assertEquals(1, session.upgradeNotices)
    }
}
