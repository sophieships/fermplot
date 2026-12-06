import { render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { makeSample } from '@/__tests__/fixtures/run';
import { SamplesTable } from '../samples-table';

vi.mock('../assay-correction-dialog', () => ({
  AssayCorrectionDialog: () => null,
}));

it('shows sample storage labels and temperatures with their origin', () => {
  render(
    <SamplesTable
      runId="run"
      samples={[
        makeSample({ id: 's1', storage_condition: { label: 'Room temperature' } }),
        makeSample({ id: 's2', storage_condition: { temperature_c: 4, origin: 'lab_preset' } }),
        makeSample({ id: 's3', storage_condition: { temperature_c: 4.2, origin: 'measured' } }),
      ]}
      canCorrect={false}
      onCorrected={vi.fn()}
    />
  );

  const table = within(screen.getByRole('table', { name: 'Samples' }));
  expect(table.getByText('Room temperature')).toBeInTheDocument();
  expect(table.getByText('4 °C (Lab preset)')).toBeInTheDocument();
  expect(table.getByText('4.2 °C (Measured)')).toBeInTheDocument();
});
