import { expect, it } from 'vitest';
import type { LayoutProposal } from '@/lib/api/endpoints/source-files';
import { draftLayout } from '../layout-answers';

it('keeps vessel assignments and a constant measurement when switching clocks', () => {
  const value = { role: 'value', time_column: 0 };
  const unused = { role: 'unread', reason: 'other' };
  const question = { evidence: [], per_column: false };
  const option = { explains: null, table: null };
  const proposal: LayoutProposal = {
    evidence: {},
    fields: {
      'header.find': ['Time (h)', 'Time (min)', 'V1 pH', 'V2 pH', 'OD dilution'],
      'columns.0': { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
      'columns.1': unused,
      'columns.2': value,
      'columns.3': value,
    },
    defaults: [
      {
        ...question,
        id: 'clock',
        kind: 'time_column',
        columns: [0, 1],
        options: [
          {
            ...option,
            id: '1',
            label: 'Time (min)',
            sets: {
              'columns.0': unused,
              'columns.1': { role: 'time', time: { kind: 'elapsed', unit: 'min' } },
              'columns.2': { ...value, time_column: 1 },
              'columns.3': { ...value, time_column: 1 },
            },
          },
        ],
      },
    ],
    questions: [
      {
        ...question,
        id: 'vessels',
        kind: 'series',
        columns: [2, 3],
        options: [
          {
            ...option,
            id: 'vessels',
            label: 'Separate vessels',
            sets: {
              series: { select: 'V1' },
              'columns.2': { series: 'V1' },
              'columns.3': { series: 'V2' },
            },
          },
        ],
      },
      {
        ...question,
        id: 'q1',
        kind: 'identifier',
        per_column: true,
        columns: [4],
        options: [{ ...option, id: 'value', label: 'Value', sets: { 'columns.4': value } }],
      },
    ],
  };
  const draft = draftLayout(proposal, { vessels: 'vessels', 'q1:4': 'value', clock: '1' });
  expect(draft.profile?.columns).toEqual([
    { role: 'unread', reason: 'other' },
    { role: 'time', time: { kind: 'elapsed', unit: 'min' } },
    { role: 'value', time_column: 1, series: 'V1' },
    { role: 'value', time_column: 1, series: 'V2' },
    { role: 'value', time_column: 1 },
  ]);
});
