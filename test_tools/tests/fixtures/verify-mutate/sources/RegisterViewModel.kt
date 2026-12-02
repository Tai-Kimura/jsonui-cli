package fixture.viewmodels

import fixture.helpers.PasswordStrength
import fixture.repositories.ApiError
import fixture.repositories.UserRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class RegisterViewModel(private val repository: UserRepository, private val scope: CoroutineScope) {
    val _data = MutableStateFlow(RegisterData())
    var onNavigate: ((String) -> Unit)? = null
    private var seq = 0

    fun onSubmit() {
        if (_data.value.isSubmitting) return
        if (_data.value.email == "") {
            _data.update { it.copy(emailError = "@register_email_required") }
            return
        }
        if (!isStrong()) return
        val current = ++seq
        _data.update { it.copy(isSubmitting = true, errorVisibility = "gone") }
        scope.launch {
            try {
                repository.createUser(_data.value.email, _data.value.password)
                if (current != seq) return@launch
                onNavigate?.invoke("complete")
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is ApiError && e.status == 409) {
                    onNavigate?.invoke("login")
                } else {
                    _data.update { it.copy(errorVisibility = "visible") }
                }
            }
            _data.update { it.copy(isSubmitting = false) }
        }
    }

    private fun isStrong(): Boolean {
        val tone = if (PasswordStrength.of(_data.value.password) == "weak") "danger" else "ok"
        _data.update { it.copy(strengthTone = tone) }
        return tone == "ok"
    }

    fun reset() {
        _data.update { it.copy(emailError = "") }
    }
}
