export class ApiError extends Error {
  constructor(readonly status: number) {
    super("HTTP " + status);
  }
}

export interface UserRepository {
  createUser(email: string, password: string): Promise<void>;
}
