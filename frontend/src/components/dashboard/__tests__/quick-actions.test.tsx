import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { QuickActions } from '../quick-actions';

describe('QuickActions', () => {
  it('links each action to its page under a sentence-case label', () => {
    render(<QuickActions />);

    expect(screen.getByText('Quick actions')).toBeInTheDocument();
    for (const [name, href] of [
      ['Upload data', '/upload'],
      ['Runs', '/runs'],
      ['Analytics', '/analytics'],
    ] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
  });
});
