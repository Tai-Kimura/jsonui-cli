package fixture.repositories

class ApiError(val status: Int) : Exception("HTTP $status")

interface UserRepository {
    suspend fun createUser(email: String, password: String)
}
