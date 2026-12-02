import { describe, expect, it } from "vitest";
import { RegisterViewModel } from "../src/viewmodels/RegisterViewModel";

describe("register.onSubmit", () => {
  it("branch 2: data.email=\"\"", async () => {
    const pushed: string[] = [];
    const vm = new RegisterViewModel({ async createUser() {} }, { push: (path: string) => { pushed.push(path); } });
    await vm.onSubmit();
    expect(vm.data.emailError).toBe("@register_email_required");
    expect(pushed).toEqual([]);
  });
});
