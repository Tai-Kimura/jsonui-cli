import Foundation

final class RegisterData {
    var email: String
    var password: String
    var passwordStrength: String
    var isSubmitting: Bool
    var emailError: String
    var strengthTone: String
    var fieldErrorsVisibility: String
    var errorMessage: String
    var retryVisibility: String
    var loginEmail: String

    init(
        email: String, password: String, passwordStrength: String, isSubmitting: Bool,
        emailError: String, strengthTone: String, fieldErrorsVisibility: String,
        errorMessage: String, retryVisibility: String, loginEmail: String
    ) {
        self.email = email
        self.password = password
        self.passwordStrength = passwordStrength
        self.isSubmitting = isSubmitting
        self.emailError = emailError
        self.strengthTone = strengthTone
        self.fieldErrorsVisibility = fieldErrorsVisibility
        self.errorMessage = errorMessage
        self.retryVisibility = retryVisibility
        self.loginEmail = loginEmail
    }
}

final class RegisterViewModel {
    let data: RegisterData
    private let useCase: RegisterUseCase
    private let navigate: (String) -> Void

    init(data: RegisterData, useCase: RegisterUseCase, navigate: @escaping (String) -> Void) {
        self.data = data
        self.useCase = useCase
        self.navigate = navigate
    }

    func onSubmit() {
        if data.email == "" {
            data.emailError = "@register_email_required"
            return
        }
        if data.passwordStrength == "weak" {
            data.strengthTone = "danger"
            return
        }
        if data.isSubmitting { return }
        data.isSubmitting = true
        _ = Task {
            do {
                try await useCase.register(email: data.email, password: data.password)
                navigate("complete")
            } catch let error as ApiError {
                data.isSubmitting = false
                let status = error.status
                if status == 409 {
                    data.loginEmail = data.email
                    navigate("login")
                } else if status == 422 {
                    data.fieldErrorsVisibility = "visible"
                } else {
                    data.errorMessage = "@register_error_busy"
                    data.retryVisibility = "visible"
                }
            }
        }
    }

    func onEmailChanged(_ value: String) {
        let email = EmailNormalizer.normalize(value)
        data.email = email
        if email == "" {
            data.emailError = "@register_email_required"
        } else if !email.contains("@") {
            data.emailError = "@register_email_invalid"
        } else {
            data.emailError = ""
        }
    }

    func onPasswordChanged(_ value: String) {
        data.password = value
        let strength = PasswordStrength.of(value)
        data.passwordStrength = strength
        if strength == "weak" {
            data.strengthTone = "danger"
        } else if strength == "medium" {
            data.strengthTone = "caution"
        } else {
            data.strengthTone = "ok"
        }
    }
}
