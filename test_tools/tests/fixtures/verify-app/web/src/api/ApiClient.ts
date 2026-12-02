// web/src/api/ApiClient.ts
export class ApiError extends Error {
  constructor(readonly status: number) {
    super("HTTP " + status);
  }
}

export interface Session {
  logout(): void;
  showUpgradeNotice(): void;
}

export class ApiClient {
  constructor(private readonly baseUrl: string, private readonly session: Session) {}
  async post(path: string, body: unknown): Promise<void> {
    const response = await fetch(this.baseUrl + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.status === 401) {
      this.session.logout();
    }
    if (response.status === 426) {
      this.session.showUpgradeNotice();
    }
    if (!response.ok) {
      throw new ApiError(response.status);
    }
  }
}
