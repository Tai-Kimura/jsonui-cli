export class PasswordStrength {
  static of(password: string): "weak" | "ok" {
    if (password.length < 8) return "weak";
    return "ok";
  }
}
