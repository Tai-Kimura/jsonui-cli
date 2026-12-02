package fixture.helpers

object PasswordStrength {
    fun of(password: String): String {
        if (password.length < 8) return "weak"
        return "ok"
    }
}
