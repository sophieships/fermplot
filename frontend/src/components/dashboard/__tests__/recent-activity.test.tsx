import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RecentActivity } from '../recent-activity';

describe('RecentActivity', () => {
  it('renders initials without requesting missing avatar assets', () => {
    const { container } = render(<RecentActivity />);

    expect(screen.getByText('Olivia Martin')).toBeInTheDocument();
    expect(screen.getByText('OM')).toBeInTheDocument();
    expect(screen.getByText('JL')).toBeInTheDocument();
    expect(container.querySelectorAll('img[src^="/avatars/"]')).toHaveLength(0);
  });
});
