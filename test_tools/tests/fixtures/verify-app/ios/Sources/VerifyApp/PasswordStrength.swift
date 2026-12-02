import Foundation

enum PasswordStrength {
    static func of(_ value: String) -> String {
        if value == "" { return "none" }
        let hasDigit = value.range(of: "[0-9]", options: .regularExpression) != nil
        let hasSymbol = value.range(of: "[^A-Za-z0-9]", options: .regularExpression) != nil
        if hasDigit && hasSymbol { return "strong" }
        if hasDigit { return "medium" }
        return "weak"
    }
}
