import { fileURLToPath } from 'node:url';
import { RuleTester } from 'eslint';
import tsParser from '@typescript-eslint/parser';
import rule from './no-handwritten-response-schema.mjs';

const ruleTester = new RuleTester({ languageOptions: { parser: tsParser } });
const endpointFilename = fileURLToPath(
  new URL('../src/lib/api/endpoints/experiment-responses.ts', import.meta.url)
);

ruleTester.run('no-handwritten-response-schema', rule, {
  valid: [
    "apiClient.get<components['schemas']['Run']>('/runs/1', config);",
    {
      filename: endpointFilename,
      code: `
        function readVersionedPage(id, resource, requestSchema) {
          return requestSchema.parse({ id, resource });
        }
        readVersionedPage(id, 'factors', RequestSchema);
      `,
    },
    {
      filename: endpointFilename,
      code: `
        import { readVersionedPage } from './unrelated';
        readVersionedPage(id, 'factors', RequestSchema);
      `,
    },
    "apiClient.post('/runs', { schema: runDefinition }, config);",
    "apiClient.post('/runs', checked(RunRequestSchema, body));",
    "apiClient.get('/export').then((response) => JSON.parse(response));",
    "apiClient.get('/artifacts/1').then((response) => StoredPayloadSchema.parse(response.payload));",
    "apiClient.get('/artifacts/1').then((response) => { return StoredPayloadSchema.safeParse(response.payload); });",
  ],
  invalid: [
    {
      code: "apiClient.get('/runs/1', { schema: z.object({ id: z.string() }) });",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.post('/runs', body, { schema: RunReceiptSchema });",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.upload('/files', formData, { schema: FileReceiptSchema });",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.request('/runs/1', { schema: RunSchema });",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "const config = { schema: RunSchema }; apiClient.getConditional('/runs/1', config);",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: 'function command(): RequestConfig { return { schema: ReceiptSchema }; }',
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      filename: endpointFilename,
      code: `
        import { readVersionedPage as readPage } from './experiment-design';
        readPage(id, 'factors', decoder, config);
      `,
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.get('/runs/1').then((run) => RunSchema.parse(run));",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "RunSchema.parse(await apiClient.get('/runs/1'));",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "RunSchema.safeParse(await apiClient.get('/runs/1'));",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.get('/runs/1').then((run) => { return RunSchema.parse(run); });",
      errors: [{ messageId: 'responseSchema' }],
    },
  ],
});
