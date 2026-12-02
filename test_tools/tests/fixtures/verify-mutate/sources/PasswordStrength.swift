enum PasswordStrength {
    static func of(_ password: String) -> String {
        if password.count < 8 { return "weak" }
        return "ok"
    }
}
