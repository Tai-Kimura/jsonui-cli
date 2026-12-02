export class ElseIf {
  pick(x: number): void {
    if (x > 1) {
      this.a();
    } else if (x > 0) {
      this.b();
    } else {
      this.c();
    }
  }
  a(): void {}
  b(): void {}
  c(): void {}
}
