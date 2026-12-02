package com.example.verifyapp

object PasswordStrength {
    fun of(value: String): String {
        if (value == "") return "none"
        val hasDigit = Regex("[0-9]").containsMatchIn(value)
        val hasSymbol = Regex("[^A-Za-z0-9]").containsMatchIn(value)
        if (hasDigit && hasSymbol) return "strong"
        if (hasDigit) return "medium"
        return "weak"
    }
}
