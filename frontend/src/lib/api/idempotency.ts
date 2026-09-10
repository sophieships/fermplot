export function newIdempotencyKey(): string {
  return `ui-${crypto.randomUUID()}`;
}
