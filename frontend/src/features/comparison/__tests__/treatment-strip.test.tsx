import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { TreatmentStrip } from '../components/treatment-strip';
import { useRunHighlight } from '../hooks/use-run-highlight';

it('previews and pins a treatment and removes all of its runs together', async () => {
  const treatments = [
    { id: 'low', name: 'Low feed', runIds: ['a', 'b', 'c'], slot: 0, dash: 0, condition: null },
    { id: 'high', name: 'High feed', runIds: ['d'], slot: 1, dash: 0, condition: null },
  ];
  const remove = vi.fn();
  function Example() {
    const highlight = useRunHighlight(['low', 'high']);
    return (
      <TreatmentStrip
        treatments={treatments}
        spread="sd"
        runCount={4}
        viewMode="grid"
        slotColor={() => '#111'}
        highlight={highlight}
        onRemove={remove}
        onAddRuns={vi.fn()}
      />
    );
  }

  const user = userEvent.setup();
  render(<Example />);
  const low = screen.getByRole('button', { name: 'Highlight Low feed in every chart' });
  const high = screen.getByRole('button', { name: 'Highlight High feed in every chart' });
  const [lowChip, highChip] = screen.getAllByTestId('cohort-chip');
  expect(within(lowChip).getByText('n = 3')).toBeVisible();
  await user.click(low);
  expect(low).toHaveAttribute('aria-pressed', 'true');
  await user.hover(high);
  expect(highChip).toHaveAttribute('data-highlighted', 'true');
  await user.unhover(high);
  expect(lowChip).toHaveAttribute('data-highlighted', 'true');
  await user.click(screen.getByRole('button', { name: 'Remove Low feed from the cohort' }));
  expect(remove).toHaveBeenCalledWith(['a', 'b', 'c']);
});
