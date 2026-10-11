import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { Alert } from '@/components/ui/alert';
import { QualityBadge, StatusBadge } from '@/components/ui/badge';
import { RunStatus } from '@/features/runs/types';
import { QUALITY_META, RUN_STATUS_META } from '@/lib/status';

afterEach(() => {
  cleanup();
});

describe('Alert', () => {
  it('interrupts for an error and waits politely for everything else', () => {
    const { rerender } = render(<Alert variant="error">Broken</Alert>);
    expect(screen.getByRole('alert')).toHaveTextContent('Broken');

    for (const variant of ['info', 'warning', 'success'] as const) {
      rerender(<Alert variant={variant}>Notice</Alert>);
      expect(screen.getByRole('status')).toHaveTextContent('Notice');
    }
  });

  it('lets a caller silence the live region when the text is already announced', () => {
    render(
      <Alert variant="error" role="presentation">
        Restated
      </Alert>
    );

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('defaults to info so a variant can never be missing', () => {
    render(<Alert>Plain</Alert>);
    expect(screen.getByRole('status')).toHaveTextContent('Plain');
  });
});

describe('StatusBadge', () => {
  it.each(Object.values(RunStatus))('prints a human label for %s, never the raw enum', (status) => {
    render(<StatusBadge status={status} />);

    const meta = RUN_STATUS_META[status];
    expect(screen.getByText(meta.label)).toBeInTheDocument();
  });

  it('labels an unknown status rather than rendering nothing', () => {
    render(<StatusBadge status="not_a_status" />);
    expect(screen.getByText('Unknown')).toBeInTheDocument();
  });
});

describe('QualityBadge', () => {
  it.each([
    'good',
    'suspect',
    'bad',
  ] as const)('pairs the %s flag with a glyph as well as a label', (quality) => {
    const { container } = render(<QualityBadge quality={quality} />);

    const meta = QUALITY_META[quality];
    expect(screen.getByText(meta.label)).toBeInTheDocument();
    expect(container.querySelector('[aria-hidden="true"]')).toHaveTextContent(meta.glyph);
  });
});
