import { RuleTester } from 'eslint';
import tsParser from '@typescript-eslint/parser';
import rule from './no-handwritten-response-schema.mjs';

const ruleTester = new RuleTester({ languageOptions: { parser: tsParser } });

ruleTester.run('no-handwritten-response-schema', rule, {
  valid: [
    "apiClient.get<components['schemas']['Run']>('/runs/1', config);",
    "readVersionedPage<Page>(id, 'factors', config);",
    "apiClient.post('/runs', { schema: runDefinition }, config);",
    "apiClient.post('/runs', checked(RunRequestSchema, body));",
    "apiClient.get('/export').then((response) => JSON.parse(response));",
    "apiClient.get('/artifacts/1').then((response) => StoredPayloadSchema.parse(response.payload));",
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
      code: "const config = { schema: RunSchema }; apiClient.getConditional('/runs/1', config);",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: 'function command(): RequestConfig { return { schema: ReceiptSchema }; }',
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "readVersionedPage(id, 'factors', PageSchema, config);",
      errors: [{ messageId: 'responseSchema' }],
    },
    {
      code: "apiClient.get('/runs/1').then((run) => RunSchema.parse(run));",
      errors: [{ messageId: 'responseSchema' }],
    },
  ],
});
