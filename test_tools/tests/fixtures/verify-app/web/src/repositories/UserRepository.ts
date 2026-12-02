// web/src/repositories/UserRepository.ts
import { ApiClient } from "../api/ApiClient";

export class UserRepository {
  constructor(private readonly client: ApiClient) {}
  async createUser(email: string, password: string): Promise<void> {
    await this.client.post("/members", { email, password });
  }
}
