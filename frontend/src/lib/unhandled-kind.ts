export function unhandledKind(kind: never): never {
  throw new Error(`Unhandled kind: ${JSON.stringify(kind)}`);
}
