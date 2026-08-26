import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { FailedRunBanner } from '@/features/comparison/components/failed-run-banner';

describe('FailedRunBanner', () => {
  // The plural branch put a space in front of its own full stop: "… did not load ."
  it('ends the sentence the same way for one run and for several', () => {
    const { rerender } = render(
      <FailedRunBanner failed={['run_b']} plotted={1} total={2} onRetry={vi.fn()} />
    );
    expect(screen.getByTestId('failed-run-banner')).toHaveTextContent('run_b did not load.');

    rerender(
      <FailedRunBanner failed={['run_b', 'run_c']} plotted={1} total={3} onRetry={vi.fn()} />
    );
    expect(screen.getByTestId('failed-run-banner')).toHaveTextContent('run_b, run_c did not load.');
  });
});
