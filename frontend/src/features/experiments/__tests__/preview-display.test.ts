import { expect, it } from 'vitest';
import { previewRefusal } from '../lib/preview-display';

it.each([
  [504, 'preview_deadline_exceeded', 'did not finish inside its 10 seconds'],
  [503, 'preview_runtime_unavailable', 'The preview runtime did not answer.'],
  [413, 'preview_input_limit', 'more eligible observations than a preview reads'],
  [413, 'preview_payload_too_large', 'larger than a preview returns'],
  [413, 'preview_request_too_large', 'larger than the 64 KiB a preview accepts'],
  [422, 'preview_validation_failed', 'The server refused this draft definition.'],
  [422, 'dimensionless_unsupported', 'No approved plan covers a dimensionless value.'],
])('names the %s refusal %s in words', (status, code, text) => {
  const refusal = previewRefusal(status, { code });
  expect(refusal).toEqual({ text: expect.stringContaining(text), reload: false });
});

it.each([
  ['pilot_plan_stale', 'Ask an operator to register and activate a plan for the current catalog.'],
  ['preview_context_changed', 'The run or experiment changed while the preview ran.'],
  [
    'preview_catalogue_changed',
    'The metric catalog changed after the plan was approved. Review the catalog, then preview again.',
  ],
  ['metric_not_approved', 'This metric is not covered by the approved plan'],
  [
    'output_conversion_not_approved',
    'This output unit or rate input basis is not covered by the approved plan',
  ],
])('invites a reload after the %s conflict', (code, text) => {
  const refusal = previewRefusal(409, { code });
  expect(refusal).toEqual({ text: expect.stringContaining(text), reload: true });
});
