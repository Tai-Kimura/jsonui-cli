package com.example.verifyapp

class UserRepository(private val client: ApiClient) {
    suspend fun createUser(email: String, password: String) {
        client.post("/members", mapOf("email" to email, "password" to password))
    }
}
