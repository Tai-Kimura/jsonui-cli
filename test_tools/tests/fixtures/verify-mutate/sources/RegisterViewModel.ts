import { ApiError, UserRepository } from "../repositories/UserRepository";
import { PasswordStrength } from "../helpers/PasswordStrength";

export class RegisterViewModel {
  data = { email: "", password: "", isSubmitting: false, emailError: "", strengthTone: "", errorVisibility: "gone" };
  seq = 0;
  constructor(private repository: UserRepository, private router: { push(path: string): void }) {}
  updateData(patch: Partial<RegisterViewModel["data"]>): void { this.data = { ...this.data, ...patch }; }

  async onSubmit(): Promise<void> {
    if (this.data.isSubmitting) return;
    if (this.data.email === "") {
      this.updateData({ emailError: "@register_email_required" });
      return;
    }
    if (!this.isStrong()) return;
    const seq = ++this.seq;
    this.updateData({ isSubmitting: true, errorVisibility: "gone" });
    try {
      await this.repository.createUser(this.data.email, this.data.password);
      if (seq !== this.seq) return;
      this.router.push("/complete");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        this.router.push("/login");
      } else {
        this.updateData({ errorVisibility: "visible" });
      }
    }
    this.updateData({ isSubmitting: false });
  }

  private isStrong(): boolean {
    const tone = PasswordStrength.of(this.data.password) === "weak" ? "danger" : "ok";
    this.updateData({ strengthTone: tone });
    return tone === "ok";
  }

  reset(): void {
    this.updateData({ emailError: "" });
  }
}
