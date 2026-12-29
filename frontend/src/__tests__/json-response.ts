/**
 * A JSON `Response` whose body no type checks. Under `stubApiFetch`, keep it for errors and
 * malformed bodies: a success is a plain body, or a `typedResponse` when it needs headers.
 */
export function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  return new Response(JSON.stringify(body), { ...init, headers });
}
