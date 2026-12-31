import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';
import { previewed } from '../../__tests__/upload-api';
import { delimited } from './layout-review-fixtures';
import { openReview, serveInspection, stubReviewApi } from './layout-review-harness';

it('keeps the first reading and assigns the other columns to the selected clock', async () => {
  const api = stubReviewApi();
  const time = { role: 'time', time: { kind: 'elapsed', unit: 'min' } };
  serveInspection(api, {
    ...delimited,
    header_row: null,
    refusal: null,
    sample: [
      { row: 0, cells: ['Column 1', 'Column 2'] },
      { row: 1, cells: ['7.1', '0'] },
      { row: 2, cells: ['6.8', '60'] },
    ],
    proposal: {
      evidence: {},
      fields: {
        'header.unnamed': true,
        'header.find': ['Column 1', 'Column 2'],
        grammar_version: 1,
        'container.kind': 'delimited',
      },
      questions: [
        {
          id: 'q1',
          kind: 'time_column',
          columns: [],
          per_column: false,
          evidence: [],
          options: [0, 1].map((p) => ({
            id: String(p),
            label: `Column ${p + 1} · Minutes`,
            sets: { [`columns.${p}`]: time },
            table: null,
            explains: null,
          })),
        },
      ],
    },
  });
  openReview();
  expect(await screen.findByRole('row', { name: '1 7.1 0' })).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: /Which column holds time/ }), {
    target: { value: '1' },
  });
  await waitFor(() =>
    expect(previewed(api)[0]?.layout_profile.columns).toEqual([
      { role: 'value', time_column: 1 },
      time,
    ])
  );
});
