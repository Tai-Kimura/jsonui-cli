import Foundation

final class RegisterUseCase {
    private let repository: UserRepository

    init(repository: UserRepository) {
        self.repository = repository
    }

    func register(email: String, password: String) async throws {
        try await repository.createUser(email: email, password: password)
    }
}
