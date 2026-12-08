import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';
import { AssayCorrectionDialog } from '../assay-correction-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  assayResultsAPI: { corrections: vi.fn(), correct: vi.fn(), create: vi.fn() },
  samplesAPI: { corrections: vi.fn(), correct: vi.fn(), create: vi.fn() },
}));

describe('AssayCorrectionDialog', () => {
  it('corrects an existing result and shows its prior reported value', async () => {
    const result = makeAssay({ id: 'r1', unit_symbol: 'g/L', value_numeric: 4.2 });
    const changed = vi.fn();
    vi.mocked(assayResultsAPI.corrections).mockResolvedValue({
      observation_id: 'r1',
      corrections: [
        {
          actor: 'Alex',
          actor_principal_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
          reason: 'Reviewed instrument output',
          corrected_at: '2025-02-19T20:00:00Z',
          data_revision: '3',
          before: { value_numeric: 4.1 },
          after: { value_numeric: 4.2 },
        },
      ],
    });
    vi.mocked(assayResultsAPI.correct).mockResolvedValue(
      commandReceipt('assay_result.correct', 'assay_result', 'r1', '4')
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AssayCorrectionDialog
          runId={result.run_id}
          target={{ result, sampleCode: 'S-2' }}
          canCorrect
          onCorrected={changed}
        />
      </QueryClientProvider>
    );

    await userEvent.click(screen.getByRole('button', { name: 'Correct result' }));
    const dialog = screen.getByRole('dialog');
    expect(await within(dialog).findByText('Reviewed instrument output')).toBeInTheDocument();
    expect(within(dialog).getByText('4.1 → 4.2')).toBeInTheDocument();
    const value = within(dialog).getByLabelText('Reported value (g/L)');
    await userEvent.clear(value);
    await userEvent.type(value, '4.3');
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Checked dilution');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(changed).toHaveBeenCalledWith('4'));
    expect(assayResultsAPI.correct).toHaveBeenCalledWith(
      'r1',
      { value_numeric: 4.3, reason: 'Checked dilution' },
      expect.any(String)
    );
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('corrects the withdrawal and offset-bearing timestamp for a selected sample', async () => {
    Element.prototype.hasPointerCapture = vi.fn(() => false);
    Element.prototype.setPointerCapture = vi.fn();
    Element.prototype.releasePointerCapture = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    const sample = makeSample({ id: 's2', sample_code: 'S-2', volume_ml: 20 });
    const changed = vi.fn();
    vi.mocked(samplesAPI.corrections).mockResolvedValue({ observation_id: 's2', corrections: [] });
    vi.mocked(samplesAPI.correct).mockResolvedValue(
      commandReceipt('sample.correct', 'sample', 's2', '5')
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AssayCorrectionDialog
          runId={sample.run_id}
          dataRevision="4"
          target={{ samples: [sample] }}
          canCorrect
          onCorrected={changed}
        />
      </QueryClientProvider>
    );
    await userEvent.click(screen.getByRole('button', { name: 'Correct sample' }));
    const dialog = screen.getByRole('dialog');
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Sample' }));
    await userEvent.click(await screen.findByRole('option', { name: 'S-2' }));
    await userEvent.type(within(dialog).getByLabelText('Withdrawal volume (mL)'), '25');
    await userEvent.selectOptions(
      within(dialog).getByLabelText('Withdrawal kind'),
      'partial_harvest'
    );
    const timestamp = within(dialog).getByLabelText('Collection timestamp (ISO 8601 with offset)');
    await userEvent.type(timestamp, '2026-03-08T04:00:00');
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Checked collection log');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save correction' }));
    expect(
      await within(dialog).findByText(/enter an ISO 8601 timestamp with a UTC offset/i)
    ).toBeInTheDocument();
    expect(samplesAPI.correct).not.toHaveBeenCalled();

    await userEvent.type(timestamp, '-08:00');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(changed).toHaveBeenCalledWith('5'));
    expect(samplesAPI.correct).toHaveBeenCalledWith(
      's2',
      {
        sample_ts_utc: '2026-03-08T04:00:00-08:00',
        volume_ml: 25,
        withdrawal_kind: 'partial_harvest',
        reason: 'Checked collection log',
      },
      expect.any(String),
      { runId: sample.run_id, revision: '4' }
    );
    expect(samplesAPI.create).not.toHaveBeenCalled();
  });
});
