import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { previewOf } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useRulePreview } from '../use-rule-preview';

const api = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
const units = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/units',
  () => ({ unitsAPI: units }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const STAGED = '11111111-1111-4111-8111-111111111111';
const CELSIUS = { id: '22222222-2222-4222-8222-222222222222', symbol: 'C' };
const TEMPERATURE = {
  id: '33333333-3333-4333-8333-333333333333',
  code: 'temperature',
  name: 'Temperature',
};
const CHANNEL = 'Qzx widget';

function sheet(name: string): LayoutFields {
  return {
    container: { kind: 'workbook', sheet: name, header_rows: 1 },
    header: { find: ['Time (h)', CHANNEL] },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  units.list.mockResolvedValue([
    { ...CELSIUS, name: 'degree Celsius', unit_type: 'temperature', base_unit_id: null },
  ]);
  api.preview.mockResolvedValue(
    previewOf({
      preview_digest: 'a'.repeat(64),
      series: [
        {
          channel: CHANNEL,
          column_position: 1,
          unit_symbol: null,
          record_count: 2,
          first: { row: 2, time_hours: 0, ts_utc: null, value_raw: '1.2', value: 1.2 },
          last: { row: 3, time_hours: 1, ts_utc: null, value_raw: '1.6', value: 1.6 },
          binding: null,
          withheld: null,
          ignore_reason: null,
        },
      ],
      accounting: null,
      refusal: {
        code: 'no_columns_matched_metric_catalog',
        message: 'No column matched.',
        context: {},
      },
    })
  );
});

const sentChannels = () => api.preview.mock.calls.at(-1)?.[1].channels;

it('keeps a rule set on one sheet off a same-named column of another', async () => {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result, rerender } = renderHook(
    ({ layout }: { layout: LayoutFields }) => useRulePreview(STAGED, layout, 'UTC'),
    { initialProps: { layout: sheet('Temperature (C)') }, wrapper }
  );
  await waitFor(() => expect(result.current.choices.has(CHANNEL)).toBe(true));

  act(() =>
    result.current.choose(CHANNEL, { action: 'metric', metric: TEMPERATURE, unitId: CELSIUS.id })
  );
  const rule = { action: 'metric', metric_id: TEMPERATURE.id, unit_id: CELSIUS.id };
  await waitFor(() => expect(sentChannels()).toEqual({ [CHANNEL]: rule }));

  rerender({ layout: sheet('Pressure (bar)') });
  await waitFor(() => expect(sentChannels()).toEqual({}));
  expect(result.current.choices.get(CHANNEL)).toEqual({
    action: 'metric',
    metric: null,
    unitId: null,
  });

  rerender({ layout: sheet('Temperature (C)') });
  await waitFor(() => expect(sentChannels()).toEqual({ [CHANNEL]: rule }));
});
