import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { PlateCell } from '@/lib/validation/screening.schema';
import { AssayPlateReview, CulturePlateReview } from '../components/plate-review';
import { ids } from './fixtures';

const cell = (well: string, state: PlateCell['state'], extra: Partial<PlateCell> = {}): PlateCell => ({
  plate_key: 'P1',
  well,
  state,
  unit_id: null,
  run_id: null,
  ...extra,
});

const fourStates: PlateCell[] = [
  cell('A01', 'unoccupied'),
  cell('A02', 'planned_unexecuted', { unit_id: ids.unit }),
  cell('A03', 'executed_no_result', { unit_id: ids.unit, run_id: ids.run }),
  cell('A04', 'executed_with_result', { unit_id: ids.unit, run_id: ids.run }),
];

function cellText(plateKey: string, well: string): string {
  return screen.getByTestId(`plate-cell-${plateKey}-${well}`).getAttribute('data-well-text') ?? '';
}

describe('CulturePlateReview', () => {
  it('lays out every position of a 96 plate', () => {
    render(<CulturePlateReview format="96" cells={fourStates} />);
    const grid = screen.getByTestId('plate-grid-scroll');
    expect(within(grid).getAllByRole('cell')).toHaveLength(96);
    expect(cellText('P1', 'H12')).toBe('not named by this file');
  });

  it('lays out every position of a 384 plate', () => {
    render(<CulturePlateReview format="384" cells={fourStates} />);
    expect(within(screen.getByTestId('plate-grid-scroll')).getAllByRole('cell')).toHaveLength(384);
    expect(screen.getByTestId('plate-cell-P1-P24')).toBeInTheDocument();
  });

  it('tells the four states apart in text, not by fill alone', () => {
    render(<CulturePlateReview format="96" cells={fourStates} />);
    expect(cellText('P1', 'A01')).toBe('Unoccupied — no active planned unit sits here');
    expect(cellText('P1', 'A02')).toBe(
      'Planned, not executed — this is the only importable state'
    );
    expect(cellText('P1', 'A03')).toBe('Executed, no assay result yet');
    expect(cellText('P1', 'A04')).toBe('Executed, with an assay result');
    const spoken = fourStates.map((entry) =>
      screen.getByText(`${entry.well}: ${cellText('P1', entry.well)}`)
    );
    expect(new Set(spoken.map((node) => node.textContent)).size).toBe(4);
  });

  it('counts each state in the legend', () => {
    render(
      <CulturePlateReview format="96" cells={[...fourStates, cell('A05', 'planned_unexecuted')]} />
    );
    const legend = screen.getByTestId('plate-legend');
    expect(
      within(legend).getByText('Planned, not executed — this is the only importable state')
        .parentElement
    ).toHaveTextContent('2');
  });

  it('carries the same positions in a keyboard-reachable table equivalent', () => {
    render(<CulturePlateReview format="96" cells={fourStates} />);
    const list = screen.getByRole('table', {
      name: /every position this file names, as a table/i,
    });
    expect(within(list).getAllByRole('row')).toHaveLength(5);
    expect(within(list).getAllByText(ids.run)).toHaveLength(2);
  });

  it('keeps a 32 px cell and scrolls the plate inside its own focusable region', () => {
    render(<CulturePlateReview format="384" cells={fourStates} />);
    const region = screen.getByTestId('plate-grid-scroll');
    expect(region.className).toContain('overflow-x-auto');
    expect(region).toHaveAttribute('tabindex', '0');
    expect(screen.getByTestId('plate-cell-P1-A01').className).toContain('min-h-8');
    expect(screen.getByTestId('plate-cell-P1-A01').className).toContain('min-w-8');
  });

  it('renders one grid per plate key', () => {
    render(
      <CulturePlateReview
        format="96"
        cells={[cell('A01', 'planned_unexecuted'), { ...cell('A01', 'unoccupied'), plate_key: 'P2' }]}
      />
    );
    expect(screen.getAllByTestId('plate-grid-scroll')).toHaveLength(2);
    expect(screen.getByTestId('plate-cell-P2-A01')).toBeInTheDocument();
  });
});

describe('AssayPlateReview', () => {
  const rows = [
    { line: 2, plate_key: 'AP1', well: 'A01', sample: 'S-1', replicate: 'r1' },
    { line: 3, plate_key: 'AP1', well: 'A02', sample: 'S-1', replicate: 'r2' },
  ];

  it('shows each well as a sample and its technical replicate', () => {
    render(<AssayPlateReview format="96" rows={rows} />);
    expect(cellText('AP1', 'A01')).toBe('sample S-1, technical replicate r1');
    expect(cellText('AP1', 'A02')).toBe('sample S-1, technical replicate r2');
  });

  it('says these wells create no run, and offers no run to navigate to', () => {
    render(<AssayPlateReview format="96" rows={rows} />);
    expect(screen.getByText(/creates no run and no condition/i)).toBeInTheDocument();
    expect(screen.queryByRole('link')).toBeNull();
    const table = screen.getByRole('table', { name: /every acquisition this file declares/i });
    expect(within(table).queryByText(/run/i)).toBeNull();
  });

  it('names both replicates of one well rather than counting them as executions', () => {
    render(
      <AssayPlateReview
        format="96"
        rows={[rows[0], { ...rows[1], well: 'A01', replicate: 'r2' }]}
      />
    );
    expect(cellText('AP1', 'A01')).toBe(
      'sample S-1, technical replicate r1; sample S-1, technical replicate r2'
    );
  });
});
