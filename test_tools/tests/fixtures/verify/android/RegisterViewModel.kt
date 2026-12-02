package com.example.signup.viewmodels

class RegisterViewModel(private val useCase: RegisterUseCase) : ViewModel() {
    private fun onSubmit() {
        if (submitting) return
        val email = _data.value.email
        if (email.isEmpty()) {
            _data.update { it.copy(emailError = "required") }
            return
        }
        viewModelScope.launch {
            try {
                useCase.register(email)
                onNavigate?.invoke(Screen.Done)
            } catch (e: HttpException) {
                when (e.code()) {
                    409 -> onNavigate?.invoke(Screen.Login)
                    else -> Log.w("register", "failed")
                }
            } catch (e: Exception) {
                error("unexpected")
            }
        }
    }
}
