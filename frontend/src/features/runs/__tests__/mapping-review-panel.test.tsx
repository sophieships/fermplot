import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { MappingReviewPanel } from '../components/mapping-review-panel';
import { APIError } from '@/lib/api/errors';
import { renderWithProviders as render } from './test-utils';

const auth = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: auth.role } },
  }),
}));

vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: {
    listForRun: vi.fn(),
    confirm: vi.fn(),
    update: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>);

vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: vi.fn(), get: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);

vi.mock('@/lib/api/endpoints/units', () => ({ unitsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>);

vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { reprocess: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>);

import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { unitsAPI } from '@/lib/api/endpoints/units';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

function metric(code: string, displayName: string) {
  return {
    id: `id-${code}`,
    code,
    display_name: displayName,
    measurement_category: null,
    default_unit_id: null,
    is_timeseries: true,
    is_active: true,
    is_reviewed: true,
    updated_at: '2026-08-01T00:00:00Z',
  };
}

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

const GRAMS_PER_LITRE = '22222222-2222-2222-2222-222222222222';
const MILLIGRAMS_PER_LITRE = '33333333-3333-3333-3333-333333333333';

const units = [
  { id: GRAMS_PER_LITRE, symbol: 'g/L', name: 'grams per liter', unit_type: 'concentration', base_unit_id: null },
  { id: MILLIGRAMS_PER_LITRE, symbol: 'mg/L', name: 'milligrams per liter', unit_type: 'concentration', base_unit_id: GRAMS_PER_LITRE },
  { id: '44444444-4444-4444-4444-444444444444', symbol: 'mM', name: 'millimolar', unit_type: 'concentration', base_unit_id: null },
  { id: '55555555-5555-5555-5555-555555555555', symbol: '%', name: 'percent', unit_type: 'dimensionless', base_unit_id: null },
  { id: '66666666-6666-6666-6666-666666666666', symbol: 'pH', name: 'pH', unit_type: 'acidity', base_unit_id: null },
];

const mapping = {
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  data_source_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
  run_id: runId,
  original_column: 'OD 600 (AU)',
  current_metric: {
    id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
    code: 'od_600',
    display_name: 'OD 600',
    version: 1,
    is_reviewed: true,
  },
  unit: {
    id: '11111111-1111-1111-1111-111111111111',
    symbol: 'AU',
    name: 'absorbance unit',
    unit_type: 'signal',
  },
  unit_resolution: 'resolved',
  unit_symbol_raw: 'AU',
  resolution_method: 'auto_created',
  confidence: 0,
  candidates: [],
  is_confirmed: false,
  data_source: {
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    run_id: runId,
    source_type: 'csv_upload',
  },
  source_data_context: {
    raw_count: 2,
    unit_raw_values: ['AU'],
    sample_values: [],
  },
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
};

describe('MappingReviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [mapping],
      total: 1,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(metricMappingsAPI.confirm).mockResolvedValue({
      ...mapping,
      is_confirmed: true,
    } as never);
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metric('od_600', 'OD 600'), metric('glucose', 'Glucose')],
      total: 2,
    } as never);
    vi.mocked(metricsAPI.get).mockImplementation(
      async (code) =>
        ({
          ...metric(code, code),
          default_unit_id: code === 'glucose' ? GRAMS_PER_LITRE : null,
        }) as never
    );
    vi.mocked(unitsAPI.list).mockResolvedValue(units);
    auth.role = 'technician';
  });

  it('loads mappings and confirms an unconfirmed mapping', async () => {
    const user = userEvent.setup();
    render(<MappingReviewPanel runId={runId} />);

    await waitFor(() => expect(screen.getByText('OD 600 (AU)')).toBeInTheDocument());
    expect(screen.getByText('Auto created')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(metricMappingsAPI.confirm).toHaveBeenCalledWith(mapping.id, expect.any(String));
    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Reprocess the source to update existing data and plots.');
    expect(metricMappingsAPI.listForRun).toHaveBeenCalledTimes(1);
  });

  it('retries a lost confirmation with its key and sends a new key after a refusal', async () => {
    const user = userEvent.setup();
    vi.mocked(metricMappingsAPI.confirm)
      .mockRejectedValueOnce(new APIError(503, 'Service Unavailable'))
      .mockRejectedValueOnce(
        new APIError(422, 'Unprocessable Content', { detail: { code: 'mapping_unresolved' } })
      )
      .mockResolvedValueOnce({ ...mapping, is_confirmed: true } as never);
    render(<MappingReviewPanel runId={runId} />);

    await user.click(await screen.findByRole('button', { name: 'Confirm' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The result could not be confirmed.');
    await user.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Assign a metric to this column before confirming it.'
    );
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    const keys = vi.mocked(metricMappingsAPI.confirm).mock.calls.map(([, key]) => key);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('assigns a metric to an unresolved, unstored column', async () => {
    const user = userEvent.setup();
    const unresolved = {
      ...mapping, current_metric: null, unit: null,
      source_data_context: { ...mapping.source_data_context, raw_count: null },
    };
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [unresolved],
      total: 1,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(metricMappingsAPI.update).mockResolvedValue({
      ...unresolved,
      current_metric: mapping.current_metric,
      resolution_method: 'manual',
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    await waitFor(() => expect(screen.getByText('Needs mapping')).toBeInTheDocument());
    expect(screen.getByRole('cell', { name: '—' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Metric for OD 600 (AU)' }));
    await user.click(await screen.findByRole('option', { name: /^Glucose/ }));

    expect(metricMappingsAPI.update).toHaveBeenCalledWith(
      unresolved.id,
      { measurement_type_code: 'glucose' },
      expect.any(String)
    );
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Confirm it, then reprocess the source');
  });

  it('says the catalogue is empty when the server has no metric to offer', async () => {
    const user = userEvent.setup();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 } as never);

    render(<MappingReviewPanel runId={runId} />);

    await user.click(await screen.findByRole('button', { name: 'Metric for OD 600 (AU)' }));
    expect(await screen.findByText('No metrics in the catalogue.')).toBeInTheDocument();
  });

  it('pages a run with 101 mappings and confirms the one on page 2', async () => {
    const user = userEvent.setup();
    const rows = Array.from({ length: 101 }, (_, index) => ({
      ...mapping,
      id: `bbbbbbbb-bbbb-bbbb-bbbb-${String(index + 1).padStart(12, '0')}`,
      original_column: `Column ${index + 1}`,
    }));
    vi.mocked(metricMappingsAPI.listForRun).mockImplementation(async (_runId, params) => {
      const offset = params?.offset ?? 0;
      const limit = params?.limit ?? 100;
      return {
        mappings: rows.slice(offset, offset + limit),
        total: rows.length,
        limit,
        offset,
        has_more: offset + limit < rows.length,
      } as never;
    });
    vi.mocked(metricMappingsAPI.confirm).mockResolvedValue({
      ...rows[100],
      is_confirmed: true,
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Next/ }));
    expect(await screen.findByText('Column 101')).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(metricMappingsAPI.confirm).toHaveBeenCalledWith(rows[100].id, expect.any(String));
    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
  });

  it('keeps the page last asked for when an earlier page answers late', async () => {
    const user = userEvent.setup();
    const rows = Array.from({ length: 101 }, (_, index) => ({
      ...mapping,
      id: `bbbbbbbb-bbbb-bbbb-bbbb-${String(index + 1).padStart(12, '0')}`,
      original_column: `Column ${index + 1}`,
    }));
    const page = (offset: number) =>
      ({
        mappings: rows.slice(offset, offset + 100),
        total: 101,
        limit: 100,
        offset,
        has_more: offset === 0,
      }) as never;
    let answerPageTwo: (value: never) => void = () => undefined;
    vi.mocked(metricMappingsAPI.listForRun).mockImplementation((_runId, params) =>
      params?.offset === 100
        ? new Promise((resolve) => {
            answerPageTwo = resolve;
          })
        : Promise.resolve(page(0))
    );

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Next/ }));
    await user.click(screen.getByRole('button', { name: /Previous/ }));
    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await act(async () => answerPageTwo(page(100)));

    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(screen.getByText('Column 1')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
  });

  it('shows persisted unit resolution and original symbols without guessing dimensionlessness', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [
        {
          ...mapping,
          id: 'unitless',
          original_column: 'pH',
          unit: null,
          unit_resolution: 'absent',
          unit_symbol_raw: null,
          source_data_context: { ...mapping.source_data_context, unit_raw_values: [] },
        },
        {
          ...mapping,
          id: 'celsius',
          original_column: 'Temp',
          unit: { ...mapping.unit, symbol: 'C' },
          unit_symbol_raw: 'C',
        },
        {
          ...mapping,
          id: 'unknown',
          original_column: 'Glucose (mystery)',
          unit: null,
          unit_resolution: 'explicit_unresolved',
          unit_symbol_raw: 'mystery',
        },
        {
          ...mapping,
          id: 'default',
          original_column: 'OD 600',
          unit_resolution: 'absent_default',
          unit_symbol_raw: null,
        },
      ],
      total: 2,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('No unit assigned')).toBeInTheDocument();
    expect(screen.getByText('Resolved')).toBeInTheDocument();
    expect(screen.getByText('Unknown unit')).toBeInTheDocument();
    expect(screen.getByText('Metric default')).toBeInTheDocument();
    expect(screen.getByText('File: mystery')).toBeInTheDocument();
    expect(screen.getByText('File: C')).toBeInTheDocument();
    expect(screen.getByText('°C')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Dimensionless/)).not.toBeInTheDocument();
  });

  describe('Confirm and reprocess', () => {
    const glucose = {
      ...mapping,
      original_column: 'GLC',
      current_metric: { ...mapping.current_metric, code: 'glucose', display_name: 'Glucose' },
      unit: null,
      unit_resolution: 'absent',
      unit_symbol_raw: null,
    };
    const confirmed = {
      ...glucose,
      unit: {
        id: MILLIGRAMS_PER_LITRE,
        symbol: 'mg/L',
        name: 'milligrams per liter',
        unit_type: 'concentration',
      },
      unit_resolution: 'resolved',
      resolution_method: 'manual',
      is_confirmed: true,
    };
    const job = {
      id: 'job-1',
      data_source_id: glucose.data_source_id,
      run_id: runId,
      status: 'pending' as const,
      created_at: '2026-10-28T00:00:00Z',
    };

    beforeEach(() => {
      vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
        mappings: [glucose],
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
      } as never);
      vi.mocked(metricMappingsAPI.update).mockResolvedValue(confirmed as never);
      vi.mocked(ingestionsAPI.reprocess).mockResolvedValue(job);
    });

    async function chooseMilligrams(user: ReturnType<typeof userEvent.setup>) {
      await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));
      await user.click(await screen.findByRole('option', { name: /^mg\/L/ }));
    }

    it('lists only the units that convert to the metric unit', async () => {
      const user = userEvent.setup();
      render(<MappingReviewPanel runId={runId} />);

      await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));

      expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
        'g/L (grams per liter)',
        'mg/L (milligrams per liter)',
      ]);
    });

    it('confirms the unit, then reprocesses the source with its own key', async () => {
      const user = userEvent.setup();
      render(<MappingReviewPanel runId={runId} />);

      await chooseMilligrams(user);
      await user.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));

      expect(await screen.findByRole('status')).toHaveTextContent(
        'GLC confirmed. Reprocessing the source.'
      );
      expect(metricMappingsAPI.update).toHaveBeenCalledWith(
        glucose.id,
        { unit_id: MILLIGRAMS_PER_LITRE, confirm: true },
        expect.any(String)
      );
      expect(ingestionsAPI.reprocess).toHaveBeenCalledWith(
        glucose.data_source_id,
        expect.any(String)
      );
      const [[, , updateKey]] = vi.mocked(metricMappingsAPI.update).mock.calls;
      const [[, reprocessKey]] = vi.mocked(ingestionsAPI.reprocess).mock.calls;
      expect(updateKey).not.toBe(reprocessKey);
      expect(screen.getByText('Confirmed')).toBeInTheDocument();
    });

    it('stops before the reprocess when the update is refused', async () => {
      const user = userEvent.setup();
      vi.mocked(metricMappingsAPI.update).mockRejectedValueOnce(
        new APIError(422, 'Unprocessable Content', { detail: { code: 'unit_not_found' } })
      );
      render(<MappingReviewPanel runId={runId} />);

      await chooseMilligrams(user);
      await user.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'This unit is not in the unit catalogue. Choose another unit.'
      );
      expect(ingestionsAPI.reprocess).not.toHaveBeenCalled();
    });

    it('retries only the reprocess, keeping the key of a lost response', async () => {
      const user = userEvent.setup();
      vi.mocked(ingestionsAPI.reprocess)
        .mockRejectedValueOnce(new APIError(503, 'Service Unavailable'))
        .mockRejectedValueOnce(
          new APIError(409, 'Conflict', { detail: { code: 'ingestion_already_active' } })
        )
        .mockResolvedValueOnce(job);
      render(<MappingReviewPanel runId={runId} />);

      await chooseMilligrams(user);
      await user.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The result could not be confirmed.'
      );

      await user.click(screen.getByRole('button', { name: 'Retry reprocess' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'This data source already has ingestion work in progress.'
      );

      await user.click(screen.getByRole('button', { name: 'Retry reprocess' }));
      expect(await screen.findByRole('status')).toHaveTextContent('Reprocessing the source.');

      expect(metricMappingsAPI.update).toHaveBeenCalledTimes(1);
      const calls = vi.mocked(ingestionsAPI.reprocess).mock.calls;
      expect(calls.map(([sourceId]) => sourceId)).toEqual(
        Array(3).fill(glucose.data_source_id)
      );
      const keys = calls.map(([, key]) => key);
      expect(keys[1]).toBe(keys[0]);
      expect(keys[2]).not.toBe(keys[1]);
      expect(screen.queryByRole('button', { name: 'Retry reprocess' })).not.toBeInTheDocument();
    });

    it('disables the action while the update and the reprocess are in flight', async () => {
      const user = userEvent.setup();
      let answerUpdate: (value: never) => void = () => undefined;
      let answerReprocess: (value: typeof job) => void = () => undefined;
      vi.mocked(metricMappingsAPI.update).mockImplementation(
        () =>
          new Promise((resolve) => {
            answerUpdate = resolve;
          })
      );
      vi.mocked(ingestionsAPI.reprocess).mockImplementation(
        () =>
          new Promise((resolve) => {
            answerReprocess = resolve;
          })
      );
      render(<MappingReviewPanel runId={runId} />);

      await chooseMilligrams(user);
      const action = screen.getByRole('button', { name: 'Confirm and reprocess' });
      await user.click(action);
      expect(action).toBeDisabled();
      expect(screen.getByRole('combobox', { name: 'Unit for GLC' })).toBeDisabled();

      await act(async () => answerUpdate(confirmed as never));
      expect(ingestionsAPI.reprocess).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: 'Confirm and reprocess' })).toBeDisabled();

      await act(async () => answerReprocess(job));
      expect(screen.getByRole('button', { name: 'Confirm and reprocess' })).toBeEnabled();
    });

    it('offers no unit picker below the technician role', async () => {
      auth.role = 'viewer';
      render(<MappingReviewPanel runId={runId} />);

      expect(await screen.findByText('GLC')).toBeInTheDocument();
      expect(screen.queryByRole('combobox', { name: 'Unit for GLC' })).not.toBeInTheDocument();
    });
  });
});
