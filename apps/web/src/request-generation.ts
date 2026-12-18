export class RequestGeneration {
  private value = 0;

  next(): number {
    this.value += 1;
    return this.value;
  }

  isCurrent(ticket: number): boolean {
    return this.value === ticket;
  }
}
