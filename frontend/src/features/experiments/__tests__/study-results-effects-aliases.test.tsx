import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { OmittedInteractions } from '../components/results-effects-aliases';

it('compares retained planned and fitted shifts even where pairwise correlation is zero', () => {
  const response = structuredClone(effectsPayload.responses[0]);
  response.fit!.model = 'main_effects';
  response.fit!.omitted_interactions = [
    {
      factors: ['X2', 'X3'],
      aliases: [],
      projections: [
        {
          levels: [null, null],
          exactly_confounded: true,
          shifts: [{ factor: 'X3', level: null, correlation: 0, coefficient: -1 / 3 }],
        },
      ],
      planned: {
        aliases: [],
        projections: [
          {
            levels: [null, null],
            exactly_confounded: false,
            shifts: [{ factor: 'X4', level: null, correlation: 1 / 3, coefficient: 1 / 3 }],
          },
        ],
      },
    },
  ];
  const retained = EffectsEvidenceSchema.parse(response);
  render(<OmittedInteractions fit={retained.fit!} />);

  expect(
    screen.getByText(/Fitted rows \(16 of 17 planned units\) · Missing response for Flask 17/)
  ).toBeVisible();
  expect(
    screen.getByText(/Exactly confounded columns · 1 of 1 fitted · 0 of 1 planned/)
  ).toBeVisible();
  const planned = within(screen.getByRole('table', { name: /^Planned/ }));
  const fitted = within(screen.getByRole('table', { name: /^Fitted/ }));
  expect(planned.getByRole('row', { name: 'X4 (linear) 0.3333 0.3333' })).toBeVisible();
  expect(fitted.getByRole('row', { name: 'X3 (linear) 0 -0.3333' })).toBeVisible();
});

it('labels the scale and relates centered coefficient shifts to level comparisons', () => {
  const fit = structuredClone(effectsPayload.responses[1].fit!);
  fit.model = 'main_effects';
  fit.omitted_interactions = [
    {
      factors: ['Temperature', 'IPTG'],
      aliases: [],
      projections: [
        { levels: ['32', '0.5'], exactly_confounded: false, shifts: [] },
        {
          levels: ['37', '0.5'],
          exactly_confounded: true,
          shifts: [{ factor: 'Temperature', level: '37', correlation: -0.5, coefficient: -1 }],
        },
      ],
    },
  ];
  render(<OmittedInteractions fit={fit} />);

  expect(screen.getByText(/per \+1 omitted interaction coefficient · log scale/)).toBeVisible();
  expect(screen.getByText(/Two-level comparison .* 2 × coefficient shift/)).toBeVisible();
  expect(screen.getByText(/Shift vs first level = K × coefficient shift/)).toBeVisible();
});

it('retains both factor names and levels in a shift of a selected interaction', () => {
  const response = structuredClone(effectsPayload.responses[0]);
  response.fit!.omitted_interactions = [
    {
      factors: ['Dose', 'Time'],
      aliases: [],
      projections: [
        {
          levels: [null, null],
          exactly_confounded: true,
          shifts: [
            {
              factor: 'Feed',
              level: 'High',
              second_factor: 'pH',
              second_level: null,
              correlation: 1,
              coefficient: 1,
            },
          ],
        },
      ],
    },
  ];
  const retained = EffectsEvidenceSchema.parse(response);
  render(<OmittedInteractions fit={retained.fit!} />);
  expect(screen.getByRole('row', { name: 'Feed (High) × pH (linear) 1 1' })).toBeVisible();
});
