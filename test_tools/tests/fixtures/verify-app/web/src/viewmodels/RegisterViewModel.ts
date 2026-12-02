import { ApiError } from "../api/ApiClient";
import { EmailNormalizer } from "../helpers/EmailNormalizer";
import { PasswordStrength, Strength } from "../helpers/PasswordStrength";
import { RegisterUseCase } from "../usecases/RegisterUseCase";

export interface RegisterData {
  email: string;
  password: string;
  passwordStrength: Strength;
  isSubmitting: boolean;
  emailError: string;
  strengthTone: string;
  fieldErrorsVisibility: string;
  errorMessage: string;
  retryVisibility: string;
  loginEmail: string;
}

export class RegisterViewModel {
  constructor(
    public data: RegisterData,
    private readonly useCase: RegisterUseCase,
    private readonly navigate: (destination: string) => void,
  ) {}

  async onSubmit(): Promise<void> {
    if (this.data.email === "") {
      this.data.emailError = "@register_email_required";
      return;
    }
    if (this.data.passwordStrength === "weak") {
      this.data.strengthTone = "danger";
      return;
    }
    if (this.data.isSubmitting) return;
    this.data.isSubmitting = true;
    try {
      await this.useCase.register(this.data.email, this.data.password);
      this.navigate("complete");
    } catch (error) {
      this.data.isSubmitting = false;
      const status = (error as ApiError).status;
      if (status === 409) {
        this.data.loginEmail = this.data.email;
        this.navigate("login");
      } else if (status === 422) {
        this.data.fieldErrorsVisibility = "visible";
      } else {
        this.data.errorMessage = "@register_error_busy";
        this.data.retryVisibility = "visible";
      }
    }
  }

  onEmailChanged(value: string): void {
    const email = EmailNormalizer.normalize(value);
    this.data.email = email;
    if (email === "") {
      this.data.emailError = "@register_email_required";
    } else if (!email.includes("@")) {
      this.data.emailError = "@register_email_invalid";
    } else {
      this.data.emailError = "";
    }
  }

  onPasswordChanged(value: string): void {
    this.data.password = value;
    const strength = PasswordStrength.of(value);
    this.data.passwordStrength = strength;
    if (strength === "weak") {
      this.data.strengthTone = "danger";
    } else if (strength === "medium") {
      this.data.strengthTone = "caution";
    } else {
      this.data.strengthTone = "ok";
    }
  }
}
