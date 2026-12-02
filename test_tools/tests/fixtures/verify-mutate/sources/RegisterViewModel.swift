import Foundation

@MainActor
final class RegisterViewModel {
    var data = RegisterData()
    var navigateTo: String? = nil
    private var seq = 0
    private let repository: UserRepository
    private var task: Task<Void, Never>? = nil

    init(repository: UserRepository) {
        self.repository = repository
    }

    func onSubmit() {
        guard !data.isSubmitting else { return }
        if data.email == "" {
            data.emailError = "@register_email_required"
            return
        }
        guard isStrong() else { return }
        seq += 1
        let current = seq
        data.isSubmitting = true
        data.errorVisibility = "gone"
        task = Task { [weak self] in
            guard let self else { return }
            do {
                try await self.repository.createUser(email: self.data.email, password: self.data.password)
                guard current == self.seq, !Task.isCancelled else { return }
                self.navigateTo = "complete"
            } catch {
                if let e = error as? ApiError, e.status == 409 {
                    self.navigateTo = "login"
                } else {
                    self.data.errorVisibility = "visible"
                }
            }
            self.data.isSubmitting = false
        }
    }

    private func isStrong() -> Bool {
        let tone = PasswordStrength.of(data.password) == "weak" ? "danger" : "ok"
        data.strengthTone = tone
        return tone == "ok"
    }

    func reset() {
        data.emailError = ""
    }
}
