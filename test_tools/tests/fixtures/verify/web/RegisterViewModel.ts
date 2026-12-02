import { ApiError } from "@/lib/api";
import { RegisterViewModelBase } from "@/generated/viewmodels/RegisterViewModelBase";
export class RegisterViewModel extends RegisterViewModelBase {
  submitting = false;

  async onSubmit(): Promise<void> {
    if (this.submitting) return;
    if (this.data.email === "") {
      this.updateData({ emailError: "required" });
      return;
    }
    this.submitting = true;
    try {
      await this.useCase.register(this.data.email, this.data.password);
      this.router.push("/register/done");
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error.status === 409) {
        this.router.push("/login");
      } else {
        console.warn("register failed", error.status);
      }
    } finally {
      this.submitting = false;
    }
  }

  onEmailChanged(value: string): void {
    this.updateData({ email: value, emailError: value === "" ? "required" : "" });
  }
}
