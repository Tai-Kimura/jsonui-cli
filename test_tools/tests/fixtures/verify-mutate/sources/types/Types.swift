struct RegisterData {
    var email = ""
    var password = ""
    var isSubmitting = false
    var emailError = ""
    var strengthTone = ""
    var errorVisibility = "gone"
}

enum ApiError: Error {
    case server(Int, String)
    var status: Int {
        switch self {
        case .server(let code, _): return code
        }
    }
}

protocol UserRepository: Sendable {
    func createUser(email: String, password: String) async throws
}
