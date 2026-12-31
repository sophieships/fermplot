import type {
  LayoutProposal,
  SourceFileInspection,
  SourceFilePreview,
  SourceFileSeries,
  SourceFileSplit,
  SourceFileSplitReceipt,
  StagedSourceFileReceipt,
} from '@/lib/api/endpoints/source-files';

const sheets: SourceFileInspection['sheets'] = [
  {
    name: 'Readme',
    kind: 'worksheet',
    hidden: false,
    rows: 2,
    columns: 1,
    unlikely: 'name',
    tables: [],
    refusal: null,
  },
  {
    name: 'Vessel 1',
    kind: 'worksheet',
    hidden: false,
    rows: 48,
    columns: 3,
    unlikely: null,
    tables: [
      {
        header_row: 1,
        header_rows: 1,
        units_row: false,
        last_row: 6,
        first_column: 'A',
        last_column: 'B',
        timed: true,
      },
      {
        header_row: 8,
        header_rows: 1,
        units_row: false,
        last_row: 48,
        first_column: 'A',
        last_column: 'C',
        timed: true,
      },
    ],
    refusal: null,
  },
  {
    name: 'Vessel 2',
    kind: 'worksheet',
    hidden: true,
    rows: 41,
    columns: 3,
    unlikely: null,
    tables: [
      {
        header_row: 1,
        header_rows: 1,
        units_row: false,
        last_row: 41,
        first_column: 'A',
        last_column: 'C',
        timed: true,
      },
    ],
    refusal: null,
  },
  {
    name: 'Chart1',
    kind: 'chart',
    hidden: false,
    rows: 0,
    columns: 0,
    unlikely: null,
    tables: [],
    refusal: null,
  },
];

const groups = [['Vessel 1', 'Vessel 2']];

export const workbookInspection: SourceFileInspection & {
  container: Extract<SourceFileInspection['container'], { kind: 'workbook' }>;
  proposal: LayoutProposal;
} = {
  schema_version: 1,
  id: '11111111-1111-4111-8111-111111111111',
  sha256: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
  container: { kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 },
  header_row: 8,
  sheets,
  groups,
  sample: [
    { row: 8, cells: ['Time (h)', 'Temp (°C)', 'pH'] },
    { row: 9, cells: ['0', '36.5', '7.2'] },
    { row: 10, cells: ['1', '36.55', '7.19'] },
    { row: 11, cells: ['2', '36.6', '7.18'] },
    { row: 12, cells: ['3', '36.65', '7.17'] },
    { row: 13, cells: ['4', '36.7', '7.16'] },
    { row: 14, cells: ['5', '36.75', '7.15'] },
    { row: 15, cells: ['6', '36.8', '7.14'] },
    { row: 16, cells: ['7', '36.85', '7.13'] },
    { row: 17, cells: ['8', '36.9', '7.12'] },
    { row: 18, cells: ['9', '36.95', '7.11'] },
    { row: 19, cells: ['10', '37', '7.1'] },
    { row: 20, cells: ['11', '37.05', '7.09'] },
    { row: 21, cells: ['12', '37.1', '7.08'] },
    { row: 22, cells: ['13', '37.15', '7.07'] },
    { row: 23, cells: ['14', '37.2', '7.06'] },
    { row: 24, cells: ['15', '37.25', '7.05'] },
    { row: 25, cells: ['16', '37.3', '7.04'] },
    { row: 26, cells: ['17', '37.35', '7.03'] },
    { row: 27, cells: ['18', '37.4', '7.02'] },
    { row: 28, cells: ['19', '37.45', '7.01'] },
  ],
  proposal: {
    fields: {
      grammar_version: 1,
      'container.kind': 'workbook',
      'container.sheet': 'Vessel 1',
      'container.header_rows': 1,
      'header.find': ['Time (h)', 'Temp (°C)', 'pH'],
      'number.missing': [],
      series: null,
      target: 'timeseries',
      'number.decimal': '.',
      'columns.0': { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
      shape: 'wide',
      'columns.1': { role: 'value', time_column: 0 },
      'columns.2': { role: 'value', time_column: 0 },
      units: 'in_header',
    },
    questions: [
      {
        id: 'q1',
        kind: 'table',
        columns: [],
        options: [
          {
            id: 't1',
            label: 'Vessel 1 A8:C48, header in row 8',
            sets: {
              'container.kind': 'workbook',
              'container.sheet': 'Vessel 1',
              'container.header_rows': 1,
              'header.find': ['Time (h)', 'Temp (°C)', 'pH'],
            },
            explains: null,
            table: { sheet: 'Vessel 1', header_row: 8 },
          },
          {
            id: 't2',
            label: 'Vessel 1 A1:B6, header in row 1',
            sets: {},
            explains: null,
            table: { sheet: 'Vessel 1', header_row: 1 },
          },
        ],
        evidence: [
          { row: 8, column: 0, text: 'Time (h)' },
          { row: 8, column: 1, text: 'Temp (°C)' },
          { row: 8, column: 2, text: 'pH' },
        ],
        per_column: false,
      },
    ],
    evidence: {
      'header.find': [
        { row: 8, column: 0, text: 'Time (h)' },
        { row: 8, column: 1, text: 'Temp (°C)' },
        { row: 8, column: 2, text: 'pH' },
      ],
      'number.decimal': [],
      'columns.0': [
        { row: 9, column: 0, text: '0' },
        { row: 10, column: 0, text: '1' },
        { row: 11, column: 0, text: '2' },
      ],
      units: [
        { row: 8, column: 0, text: 'Time (h)' },
        { row: 8, column: 1, text: 'Temp (°C)' },
      ],
    },
  },
  channels: [],
  refusal: null,
  layout_fingerprint: null,
  matches: [],
  matches_limited: false,
};

export const offlineTableInspection: SourceFileInspection = {
  schema_version: 1,
  id: '11111111-1111-4111-8111-111111111111',
  sha256: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
  container: { kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 },
  header_row: 1,
  sheets,
  groups,
  sample: [
    { row: 1, cells: ['Time (h)', 'OD600'] },
    { row: 2, cells: ['0', '0.1'] },
    { row: 3, cells: ['8', '0.3'] },
    { row: 4, cells: ['16', '0.5'] },
    { row: 5, cells: ['24', '0.7'] },
    { row: 6, cells: ['32', '0.9'] },
  ],
  proposal: {
    fields: {
      grammar_version: 1,
      'container.kind': 'workbook',
      'container.sheet': 'Vessel 1',
      'container.header_rows': 1,
      'header.find': ['Time (h)', 'OD600'],
      'number.missing': [],
      series: null,
      target: 'timeseries',
      'number.decimal': '.',
      'columns.0': { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
      shape: 'wide',
      'columns.1': { role: 'value', time_column: 0 },
      units: 'in_header',
    },
    questions: [],
    evidence: {
      'header.find': [
        { row: 1, column: 0, text: 'Time (h)' },
        { row: 1, column: 1, text: 'OD600' },
      ],
      'number.decimal': [],
      'columns.0': [
        { row: 2, column: 0, text: '0' },
        { row: 3, column: 0, text: '8' },
        { row: 4, column: 0, text: '16' },
      ],
      units: [{ row: 1, column: 0, text: 'Time (h)' }],
    },
  },
  channels: [],
  refusal: null,
  layout_fingerprint: null,
  matches: [],
  matches_limited: false,
};

export const readmeInspection: SourceFileInspection = {
  ...workbookInspection,
  container: null,
  header_row: null,
  sample: [],
  proposal: null,
  refusal: {
    code: 'layout_not_tabular',
    message: "Sheet 'Readme' holds no header above rows of readings",
    context: { reason: 'no_header', sheet: 'Readme' },
  },
};

export const headerRowOutOfRange = {
  detail: {
    header_row: 99,
    rows: 48,
    sheet: 'Vessel 1',
    code: 'layout_header_row_out_of_range',
    message: "Row 99 of sheet 'Vessel 1' is blank or past its last row, 48",
  },
};

export const STAGED_ID = '11111111-1111-4111-8111-111111111111';
const SPLIT_ID = '22222222-2222-4222-8222-222222222222';

function uuid(kind: number, position: number): string {
  return `${kind}0000000-0000-4000-8000-${String(position).padStart(12, '0')}`;
}

export const PLATE = Array.from(
  { length: 96 },
  (_, index) => `${'ABCDEFGH'[Math.floor(index / 12)]}${String((index % 12) + 1).padStart(2, '0')}`
);

export function seriesListing(labels: readonly string[]): SourceFileSeries {
  return {
    id: STAGED_ID,
    sha256: 'a'.repeat(64),
    profile_digest: 'b'.repeat(64),
    series: labels.map((label) => ({ label, row_count: 100 })),
    refusal: null,
  };
}

export const splitReceipt: SourceFileSplitReceipt = {
  receipt_id: '33333333-3333-4333-8333-333333333333',
  operation: 'source_files.split',
  idempotency_key: 'split-key',
  status_code: 202,
  committed_at: '2026-11-15T10:00:00Z',
  result: { kind: 'source_file_split', id: SPLIT_ID },
};

/** Each label's series of a split, completed unless `failed` names its failure code. */
export function splitOutcome(
  labels: readonly string[],
  failed: Readonly<Record<string, string>>
): SourceFileSplit {
  const codes = [...new Set(Object.values(failed))];
  return {
    id: SPLIT_ID,
    uploaded_file_id: STAGED_ID,
    filename: 'plate.csv',
    active: 0,
    series: labels.map((label, position) => ({
      position,
      series: label,
      run: { id: uuid(1, position), name: `plate ${label}` },
      data_source_id: uuid(2, position),
      job_id: uuid(3, position),
      status: failed[label] ? 'failed' : 'completed',
      destination: null,
      failure: failed[label]
        ? { code: failed[label], message: `Cell C9 of ${label} is not a number` }
        : null,
    })),
    failures: codes.map((code) => {
      const series = labels.filter((label) => failed[label] === code);
      return { code, count: series.length, series };
    }),
  };
}

export function inspectionOf(patch: Partial<SourceFileInspection> = {}): SourceFileInspection {
  return {
    schema_version: 1,
    id: STAGED_ID,
    sha256: 'a'.repeat(64),
    container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'comma' },
    header_row: 1,
    sheets: [],
    groups: [],
    sample: [],
    accepted_readers: ['timeseries'],
    proposal: null,
    channels: [],
    refusal: null,
    layout_fingerprint: null,
    matches: [],
    matches_limited: false,
    ...patch,
  };
}

export function stagedReceipt(id = STAGED_ID): StagedSourceFileReceipt {
  return {
    receipt_id: '33333333-3333-4333-8333-333333333333',
    operation: 'source_files.stage',
    idempotency_key: 'stage-key',
    status_code: 201,
    committed_at: '2026-11-15T10:00:00Z',
    result: { kind: 'staged_source_file', id },
  };
}

export function previewOf(patch: Partial<SourceFilePreview> = {}): SourceFilePreview {
  return {
    schema_version: 1,
    id: STAGED_ID,
    sha256: 'a'.repeat(64),
    profile_digest: 'b'.repeat(64),
    layout_fingerprint: 'layout-v1:example',
    preview_digest: 'd'.repeat(64),
    series: [],
    accounting: null,
    refusal: null,
    ...patch,
  };
}

export function previewAccounting(
  patch: Partial<NonNullable<SourceFilePreview['accounting']>> = {}
): NonNullable<SourceFilePreview['accounting']> {
  return {
    total_rows: 3,
    preamble_rows: 0,
    first_column: 0,
    preamble_sample: [],
    selected_sample: [],
    header_row: 1,
    header_rows: null,
    units_row: null,
    rows_read: 2,
    rows_excluded: 0,
    rows_unread: 0,
    blank_rows: 0,
    unread_row_numbers: [],
    unread_sample: [],
    source_marks: [],
    sheet: null,
    date_epoch: null,
    excel_time_rows: null,
    hidden_columns: null,
    hidden_rows: null,
    sheet_hidden: null,
    rows_outside_block: null,
    block_sample: [],
    ...patch,
  };
}
