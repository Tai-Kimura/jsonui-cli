package com.example.verifyapp

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

class ApiError(val status: Int) : Exception("HTTP $status")

interface Session {
    fun logout()
    fun showUpgradeNotice()
}

class ApiClient(private val baseUrl: String, private val session: Session) {
    suspend fun post(path: String, body: Map<String, String>) {
        val json = body.entries.joinToString(",", "{", "}") { "\"${it.key}\":\"${it.value}\"" }
        val request = Request.Builder()
            .url(baseUrl + path)
            .post(json.toRequestBody("application/json".toMediaType()))
            .build()
        val response = withContext(Dispatchers.IO) {
            OkHttpClient().newCall(request).execute()
        }
        response.close()
        if (response.code == 401) {
            session.logout()
        }
        if (response.code == 426) {
            session.showUpgradeNotice()
        }
        if (!response.isSuccessful) {
            throw ApiError(response.code)
        }
    }
}
