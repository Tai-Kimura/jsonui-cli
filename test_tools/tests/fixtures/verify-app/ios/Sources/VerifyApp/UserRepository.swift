import Foundation

final class UserRepository {
    private let client: ApiClient

    init(client: ApiClient) {
        self.client = client
    }

    func createUser(email: String, password: String) async throws {
        try await client.post("/members", body: ["email": email, "password": password])
    }
}
