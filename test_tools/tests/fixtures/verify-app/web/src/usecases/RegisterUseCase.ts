// web/src/usecases/RegisterUseCase.ts
import { UserRepository } from "../repositories/UserRepository";

export class RegisterUseCase {
  constructor(private readonly repository: UserRepository) {}
  async register(email: string, password: string): Promise<void> {
    await this.repository.createUser(email, password);
  }
}
