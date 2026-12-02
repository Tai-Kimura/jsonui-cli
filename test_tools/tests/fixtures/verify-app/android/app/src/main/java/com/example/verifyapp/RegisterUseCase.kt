package com.example.verifyapp

class RegisterUseCase(private val repository: UserRepository) {
    suspend fun register(email: String, password: String) {
        repository.createUser(email, password)
    }
}
