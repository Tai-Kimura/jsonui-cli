import { describe, expect, it } from "vitest";
import { PasswordStrength } from "../../../src/helpers/PasswordStrength";

describe("PasswordStrength", () => {
  it("empty_is_none", () => {
    expect(PasswordStrength.of("")).toBe("none");
  });

  it("letters_only_is_weak", () => {
    expect(PasswordStrength.of("abcdefgh")).toBe("weak");
  });

  it("alnum_is_medium", () => {
    expect(PasswordStrength.of("abc12345")).toBe("medium");
  });

  it("alnum_symbol_is_strong", () => {
    expect(PasswordStrength.of("abc123!?wxyz")).toBe("strong");
  });
});
