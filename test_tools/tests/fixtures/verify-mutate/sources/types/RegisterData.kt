package fixture.viewmodels

data class RegisterData(
    val email: String = "",
    val password: String = "",
    val isSubmitting: Boolean = false,
    val emailError: String = "",
    val strengthTone: String = "",
    val errorVisibility: String = "gone",
)
