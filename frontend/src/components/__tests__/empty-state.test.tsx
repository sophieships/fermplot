import { IconDatabase } from '@tabler/icons-react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

describe('EmptyState', () => {
  it('names what is missing and says one thing about it', () => {
    render(
      <EmptyState
        icon={IconDatabase}
        title="No runs yet"
        description="A run appears here as soon as you bring data in."
      />
    );

    expect(screen.getByRole('heading', { name: 'No runs yet' })).toBeInTheDocument();
    expect(
      screen.getByText('A run appears here as soon as you bring data in.')
    ).toBeInTheDocument();
  });

  it('renders no action when none is given', () => {
    render(<EmptyState title="No runs yet" description="Nothing to show." />);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('renders the action it is given', () => {
    render(
      <EmptyState
        title="No runs yet"
        description="Nothing to show."
        action={<Button variant="outline">Clear filters</Button>}
      />
    );

    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
  });

  it('passes attributes through to the container, so a caller keeps its test id', () => {
    render(
      <EmptyState title="No runs yet" description="Nothing to show." data-testid="runs-empty" />
    );

    expect(screen.getByTestId('runs-empty')).toHaveAttribute('data-slot', 'empty-state');
  });
});
