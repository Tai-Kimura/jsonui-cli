// web/src/helpers/PasswordStrength.ts
export type Strength = "none" | "weak" | "medium" | "strong";

export class PasswordStrength {
  static of(value: string): Strength {
    if (value === "") return "none";
    const hasDigit = /[0-9]/.test(value);
    const hasSymbol = /[^A-Za-z0-9]/.test(value);
    if (hasDigit && hasSymbol) return "strong";
    if (hasDigit) return "medium";
    return "weak";
  }
}
