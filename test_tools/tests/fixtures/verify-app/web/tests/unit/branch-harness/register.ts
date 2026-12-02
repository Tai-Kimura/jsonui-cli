import { applyDeclaredKeys, settle } from "../generated/jsonui-branch-runtime";
import { ApiClient, Session } from "../../../src/api/ApiClient";
import { UserRepository } from "../../../src/repositories/UserRepository";
import { RegisterUseCase } from "../../../src/usecases/RegisterUseCase";
import { RegisterData, RegisterViewModel } from "../../../src/viewmodels/RegisterViewModel";

export const apiOrigins = ["https://api.verify-app.test"];

export function createHarness() {
  const navigations: string[] = [];
  const session: Session = { logout() {}, showUpgradeNotice() {} };
  const data: RegisterData = {
    email: "taro@example.com", password: "abc123!?wxyz", passwordStrength: "strong", isSubmitting: false,
    emailError: "", strengthTone: "", fieldErrorsVisibility: "", errorMessage: "", retryVisibility: "", loginEmail: "",
  };
  const client = new ApiClient(apiOrigins[0], session);
  const vm = new RegisterViewModel(data, new RegisterUseCase(new UserRepository(client)),
    (destination) => { navigations.push(destination); });
  return {
    vm,
    readField(name: string): unknown { return (vm.data as unknown as Record<string, unknown>)[name]; },
    invoke(name: string): unknown { throw new Error(`branch-harness: '${name}' is not bound in the data store`); },
    setState(state: Record<string, unknown>): void { applyDeclaredKeys(vm.data, state); },
    expectTransition(destination: string): void {
      const last = navigations[navigations.length - 1];
      if (last !== destination) throw new Error(`expected transition to '${destination}', got '${last ?? "none"}'`);
    },
    resolveString(key: string): string { return "@" + key; },
    settle(): Promise<void> { return settle(); },
    tearDown(): void {},
  };
}
