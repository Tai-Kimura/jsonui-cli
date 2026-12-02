import { afterEach, describe, expect, it } from "vitest";
import { ApiClient, ApiError, Session } from "../../../src/api/ApiClient";

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Every request is answered with `status` and an empty body. */
function answerWith(status: number): void {
  globalThis.fetch = async () => new Response(null, { status });
}

function countingSession() {
  const calls = { logout: 0, showUpgradeNotice: 0 };
  const session: Session = {
    logout() { calls.logout += 1; },
    showUpgradeNotice() { calls.showUpgradeNotice += 1; },
  };
  return { calls, session };
}

const body = { email: "taro@example.com", password: "abc123!?wxyz" };

describe("ApiClient", () => {
  it("unauthorized_logs_out", async () => {
    answerWith(401);
    const { calls, session } = countingSession();
    const client = new ApiClient("https://api.verify-app.test", session);
    await expect(client.post("/members", body)).rejects.toBeInstanceOf(ApiError);
    expect(calls.logout).toBe(1);
  });

  it("upgrade_required_shows_notice", async () => {
    answerWith(426);
    const { calls, session } = countingSession();
    const client = new ApiClient("https://api.verify-app.test", session);
    await expect(client.post("/members", body)).rejects.toBeInstanceOf(ApiError);
    expect(calls.showUpgradeNotice).toBe(1);
  });
});
