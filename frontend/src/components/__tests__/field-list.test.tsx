import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { FieldList } from '@/components/field-list';

function entries(): string[] {
  return Array.from(document.querySelectorAll('dl > div')).map(
    (row) => `${row.querySelector('dt')?.textContent}: ${row.querySelector('dd')?.textContent}`
  );
}

describe('FieldList', () => {
  it('labels each field and formats its value by type', () => {
    render(<FieldList value={{ vessel_id: 'V-12', included: true, observation_count: 1200 }} />);

    expect(entries()).toEqual(['Vessel ID: V-12', 'Included: Yes', 'Observation count: 1,200']);
  });

  it('nests an object under its label', () => {
    render(<FieldList value={{ window: { start_hours: 2.5, end_hours: null } }} />);

    expect(screen.getByText('Window')).toBeInTheDocument();
    expect(screen.getByText('Start hours').nextSibling?.textContent).toBe('2.5');
    expect(screen.getByText('End hours').nextSibling?.textContent).toBe('--');
  });

  it('shows a scalar on its own', () => {
    render(<FieldList value={42.125} />);

    expect(screen.getByText('42.13')).toBeInTheDocument();
  });
});
