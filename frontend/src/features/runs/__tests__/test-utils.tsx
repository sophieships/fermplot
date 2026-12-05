import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderOptions, screen } from '@testing-library/react';
import type { ReactElement, ReactNode } from 'react';
import { type Mock, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { type Theme, ThemeProvider } from '@/components/theme-provider';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import { RunStatus } from '@/lib/run-status';
import { type RunView } from '../types';

Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: vi.fn().mockImplementation((query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })),
});

Object.defineProperty(window.URL, 'createObjectURL', {
  writable: true,
  value: vi.fn(() => 'mock-object-url'),
});

Object.defineProperty(window.URL, 'revokeObjectURL', {
  writable: true,
  value: vi.fn(),
});

interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
  initialTheme?: Theme;
  url?: string;
}

export function renderWithProviders(ui: ReactElement, options: CustomRenderOptions = {}) {
  const { initialTheme = 'light', url = '/', ...renderOptions } = options;
  // A client per render: a shared client would carry one case's cached references into the next.
  const queryClient = createTestQueryClient();

  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        <ThemeProvider defaultTheme={initialTheme}>{children}</ThemeProvider>
      </QueryClientProvider>
    );
  }

  return renderAt(url, ui, { ...renderOptions, wrapper: Wrapper });
}

export function generateTestRun(overrides: Partial<RunView> = {}): RunView {
  const baseRun: RunView = {
    id: `test-run-${Math.random().toString(36).substr(2, 9)}`,
    name: `BPR-2024-${Math.floor(Math.random() * 999)
      .toString()
      .padStart(3, '0')}`,
    status: RunStatus.COMPLETED,
    startTime: new Date('2024-01-15T08:00:00Z'),
    endTime: new Date('2024-01-22T20:30:00Z'),
    createdAt: new Date('2024-01-14T10:00:00Z'),
    experimentId: 'test-exp-1',
    tags: [],
  };

  return { ...baseRun, ...overrides };
}

function getTestStatus(index: number): RunStatus {
  const statuses = [RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.DRAFT, RunStatus.ARCHIVED];
  return statuses[index % 4];
}

export function generateTestRuns(count: number, overrides: Partial<RunView> = {}): RunView[] {
  return Array.from({ length: count }, (_, index) =>
    generateTestRun({
      id: `test-run-${index + 1}`,
      name: `BPR-2024-${(index + 1).toString().padStart(3, '0')}`,
      experimentId: `test-exp-${(index % 3) + 1}`,
      status: getTestStatus(index),
      ...overrides,
    })
  );
}

export const metricMapping = {
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  data_source_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
  run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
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
  admissible_unit_ids: null,
  resolution_method: 'auto_created',
  confidence: 0,
  candidates: [],
  is_confirmed: false,
  ignore_reason: null,
  source_profile: null,
  data_source: {
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
    source_type: 'csv_upload',
    source_name: null,
    uploaded_file_id: null,
    uploaded_filename: null,
    checksum: null,
    ingested_at: null,
  },
  source_data_context: {
    raw_count: 2,
    unit_raw_values: ['AU'],
    time_hours_min: null,
    time_hours_max: null,
    value_numeric_min: null,
    value_numeric_max: null,
    sample_values: [],
  },
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
} satisfies MetricMapping;

const molarFlowId = '10000000-0000-0000-0000-000000000001';

export const gasFlowUnits = [
  unitFixture({
    id: molarFlowId,
    symbol: 'mol/h',
    name: 'molar flow',
    unit_type: 'molar_flow',
    base_unit_id: null,
  }),
  unitFixture({
    id: '10000000-0000-0000-0000-000000000002',
    symbol: 'SL/h 20°C 1 atm',
    name: 'hourly reference',
    unit_type: 'molar_flow',
    base_unit_id: molarFlowId,
  }),
  unitFixture({
    id: '10000000-0000-0000-0000-000000000003',
    symbol: 'SL/min 20°C 1 atm',
    name: 'minute reference',
    unit_type: 'molar_flow',
    base_unit_id: molarFlowId,
  }),
];

export function dataRows(): HTMLElement[] {
  return screen.getAllByRole('row').filter((row) => row.id.startsWith('runs-row-'));
}

export function runCheckbox(name: string): HTMLElement {
  return screen.getByRole('checkbox', { name: `Select ${name}` });
}

export function failFirstRead(requests: Mock<typeof fetch>, pathname: string, detail: string) {
  const serve = requests.getMockImplementation();
  if (!serve) throw new Error('The fetch double has no implementation to fall back to');
  let failed = false;
  requests.mockImplementation(async (input, init) => {
    if (!failed && new URL(String(input)).pathname === pathname) {
      failed = true;
      return jsonResponse({ detail }, { status: 500 });
    }
    return serve(input, init);
  });
}

export * from '@testing-library/react';
export { default as userEvent } from '@testing-library/user-event';
export { renderWithProviders as render };
