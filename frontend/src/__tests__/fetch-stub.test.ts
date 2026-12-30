import { expect, it } from 'vitest';
import { createApiFetchStub, inTurn, refusal, typedResponse } from './fetch-stub';
import { jsonResponse } from './json-response';

const URL_ROOT = 'http://localhost/api';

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
