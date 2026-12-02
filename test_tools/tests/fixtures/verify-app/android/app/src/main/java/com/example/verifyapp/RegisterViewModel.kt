package com.example.verifyapp

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

class RegisterData(
    var email: String, var password: String, var passwordStrength: String, var isSubmitting: Boolean,
    var emailError: String, var strengthTone: String, var fieldErrorsVisibility: String,
    var errorMessage: String, var retryVisibility: String, var loginEmail: String,
)

class RegisterViewModel(
    val data: RegisterData,
    private val useCase: RegisterUseCase,
    private val scope: CoroutineScope,
    private val navigate: (String) -> Unit,
) {
    fun onSubmit() {
        if (data.email == "") {
            data.emailError = "@register_email_required"
            return
        }
        if (data.passwordStrength == "weak") {
            data.strengthTone = "danger"
            return
        }
        if (data.isSubmitting) return
        data.isSubmitting = true
        scope.launch {
            try {
                useCase.register(data.email, data.password)
                navigate("complete")
            } catch (error: ApiError) {
                data.isSubmitting = false
                val status = error.status
                if (status == 409) {
                    data.loginEmail = data.email
                    navigate("login")
                } else if (status == 422) {
                    data.fieldErrorsVisibility = "visible"
                } else {
                    data.errorMessage = "@register_error_busy"
                    data.retryVisibility = "visible"
                }
            }
        }
    }

    fun onEmailChanged(value: String) {
        val email = EmailNormalizer.normalize(value)
        data.email = email
        if (email == "") {
            data.emailError = "@register_email_required"
        } else if (!email.contains("@")) {
            data.emailError = "@register_email_invalid"
        } else {
            data.emailError = ""
        }
    }

    fun onPasswordChanged(value: String) {
        data.password = value
        val strength = PasswordStrength.of(value)
        data.passwordStrength = strength
        if (strength == "weak") {
            data.strengthTone = "danger"
        } else if (strength == "medium") {
            data.strengthTone = "caution"
        } else {
            data.strengthTone = "ok"
        }
    }
}
