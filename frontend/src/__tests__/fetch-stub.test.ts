import { describe, expect, it } from 'vitest';
import {
  createApiFetchStub,
  deferredBody,
  deferredReply,
  inTurn,
  refusal,
  stubApiFetch,
  typedResponse,
} from './fetch-stub';
import { jsonResponse } from './json-response';

const URL_ROOT = 'http://localhost/api';

it('matches a route by method and path and records the request', async () => {
  const api = createApiFetchStub();
  api.on('post', '/api/metrics/{code}/review', refusal(409, { code: 'already_reviewed' }));
  const response = await api.fetch(`${URL_ROOT}/metrics/od%20600/review?rev=1&rev=2`, {
    method: 'POST',
    body: JSON.stringify({ note: 'ok' }),
    headers: { 'If-Match': '"3"' },
  });

  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ detail: { code: 'already_reviewed' } });
  const request = api.lastRequest('post', '/api/metrics/{code}/review');
  expect(request.pathParams).toEqual({ code: 'od 600' });
  expect(request.query.getAll('rev')).toEqual(['1', '2']);
  expect(request.body).toEqual({ note: 'ok' });
  expect(request.headers.get('If-Match')).toBe('"3"');
  expect(api.requestsTo('get', /review$/)).toEqual([]);
});

it('names an unanswered request instead of inventing a reply', async () => {
  const api = createApiFetchStub();
  api.on('get', '/api/metrics/{code}', () => new Response('metric'));
  await expect(api.fetch(`${URL_ROOT}/metrics/ph/review`)).rejects.toThrow(
    'No stubbed reply for GET /api/metrics/ph/review'
  );
  await expect(api.fetch(`${URL_ROOT}/metrics/ph`, { method: 'DELETE' })).rejects.toThrow(
    'No stubbed reply for DELETE /api/metrics/ph'
  );
});

it('answers from the latest registration, takes turns, and sends null as no content', async () => {
  const api = createApiFetchStub();
  const read = async () => (await api.fetch(`${URL_ROOT}/units`)).text();
  api.on('get', '/api/units', refusal(500, 'replaced'));
  api.on(
    'get',
    /^\/api\/units$/,
    inTurn(new Response('first'), () => new Response('then'))
  );
  expect([await read(), await read(), await read()]).toEqual(['first', 'then', 'then']);
  api.on('get', /units/, null);
  expect((await api.fetch(`${URL_ROOT}/units`)).status).toBe(204);
});

it('keeps headers, and answers a repeated read of one Response', async () => {
  const api = createApiFetchStub();
  api.on('get', /units/, new Response('[]', { headers: { ETag: '"7"', Vary: 'Cookie' } }));
  for (let read = 0; read < 2; read += 1) {
    const response = await api.fetch(`${URL_ROOT}/units`);
    expect(await response.text()).toBe('[]');
    expect(response.headers.get('ETag')).toBe('"7"');
    expect(response.headers.get('Vary')).toBe('Cookie');
  }
});

it('sends a typed response under its own status and headers', async () => {
  const api = createApiFetchStub();
  const units = typedResponse([], { status: 201, headers: { ETag: '"7"' } });
  api.on('get', '/api/units', inTurn(refusal(503, 'Busy'), units));
  expect((await api.fetch(`${URL_ROOT}/units`)).status).toBe(503);
  const response = await api.fetch(`${URL_ROOT}/units`);
  expect(response.status).toBe(201);
  expect(response.headers.get('ETag')).toBe('"7"');
  expect(await response.json()).toEqual([]);
});

it('checks a typed response against the schema of its route', async () => {
  const api = createApiFetchStub();
  // @ts-expect-error -- `entry_roles` is required.
  api.on('get', '/api/balance-methods', typedResponse({ methods: [] }));
  // @ts-expect-error -- A reply in turn is checked too.
  api.on('get', '/api/balance-methods', inTurn(refusal(503, ''), typedResponse({ methods: [] })));
  const wrapped = typedResponse(jsonResponse({ methods: [] }));
  // @ts-expect-error -- A wrapped `Response` would be sent as `{}`.
  api.on('get', '/api/balance-methods', inTurn(refusal(503, 'Busy'), wrapped));
  // @ts-expect-error -- The order of the replies does not matter.
  api.on('get', '/api/balance-methods', inTurn(wrapped, refusal(503, 'Busy')));
  api.on('get', '/api/balance-methods', typedResponse({ entry_roles: [], methods: [] }));
  const response = await api.fetch(`${URL_ROOT}/balance-methods`);
  expect(await response.json()).toEqual({ entry_roles: [], methods: [] });
});

it('rejects an aborted request while its reply is still pending', async () => {
  const api = createApiFetchStub();
  const reply = deferredReply<unknown>();
  api.on('get', /units/, reply.promise);
  const controller = new AbortController();
  const aborted = api.fetch(`${URL_ROOT}/units`, { signal: controller.signal });
  const kept = api.fetch(`${URL_ROOT}/units`);
  controller.abort();
  await expect(aborted).rejects.toMatchObject({ name: 'AbortError' });
  reply.resolve([1]);
  expect(await (await kept).json()).toEqual([1]);
});

it('rejects an already aborted request without using up a reply', async () => {
  const api = createApiFetchStub();
  api.on('get', /units/, inTurn(new Response('first'), new Response('second')));
  await expect(
    api.fetch(`${URL_ROOT}/units`, { signal: AbortSignal.abort() })
  ).rejects.toMatchObject({ name: 'AbortError' });
  expect(await (await api.fetch(`${URL_ROOT}/units`)).text()).toBe('first');
});

it('delivers a deferred body even after its request is aborted', async () => {
  const api = createApiFetchStub();
  const late = deferredBody<number[]>();
  api.on('get', /units/, late.response);
  const controller = new AbortController();
  const response = await api.fetch(`${URL_ROOT}/units`, { signal: controller.signal });
  const body = response.json();
  controller.abort();
  late.resolve([1]);
  expect(await body).toEqual([1]);
});

describe('stubApiFetch', () => {
  it('answers global fetch while its test runs', async () => {
    stubApiFetch().on('get', /units/, new Response('stubbed'));
    expect(await (await fetch(`${URL_ROOT}/units`)).text()).toBe('stubbed');
  });

  it('leaves neither its replies nor its calls to the next test', async () => {
    expect(fetch).not.toHaveBeenCalled();
    await expect(fetch(`${URL_ROOT}/units`)).rejects.toThrow('Unexpected fetch');
  });
});
