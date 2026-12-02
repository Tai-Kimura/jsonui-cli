import Foundation

final class RegisterViewModel {
    var data = RegisterData()

    func onSubmit() {
        guard !submitting else { return }
        if data.email.isEmpty {
            data.emailError = "required"
            return
        }
        submitting = true
        task = Task { @MainActor [weak self] in
            do {
                try await self?.useCase.register()
                self?.navigateToDone = true
            } catch ApiError.status(409) {
                self?.navigateToLogin = true
            } catch {
                fatalError("unexpected")
            }
        }
    }
}
