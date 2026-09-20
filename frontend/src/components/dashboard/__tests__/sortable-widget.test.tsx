import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SortableWidget } from '../sortable-widget';

const sortable = vi.hoisted(() => ({
  transform: null as { x: number; y: number; scaleX: number; scaleY: number } | null,
  isDragging: false,
}));

vi.mock('@dnd-kit/sortable', () => ({
  useSortable: () => ({
    attributes: {},
    listeners: {},
    setNodeRef: vi.fn(),
    transform: sortable.transform,
    transition: undefined,
    isDragging: sortable.isDragging,
  }),
}));

function renderWidget(isEditing = true) {
  return render(
    <SortableWidget id="stats" title="Key metrics" isEditing={isEditing}>
      <div>widget body</div>
    </SortableWidget>
  );
}

beforeEach(() => {
  sortable.transform = null;
  sortable.isDragging = false;
});

describe('SortableWidget', () => {
  it('translates without the sorting scale, so the widget keeps its size (#903)', () => {
    sortable.transform = { x: 120, y: -40, scaleX: 0.13, scaleY: 3.4 };
    renderWidget();

    const widget = screen.getByTestId('widget-stats');

    expect(widget.style.transform).toBe('translate3d(120px, -40px, 0)');
    expect(widget.style.transform).not.toContain('scale');
  });

  it('shows a drop placeholder and hides the content while dragging', () => {
    sortable.isDragging = true;
    renderWidget();

    expect(screen.getByTestId('widget-placeholder-stats')).toBeInTheDocument();
    expect(screen.getByText('widget body').parentElement).toHaveClass('invisible');
  });

  it('gives the widget its own named handle in edit mode', () => {
    renderWidget();

    expect(screen.getByRole('button', { name: 'Move Key metrics' })).toBeInTheDocument();
  });

  it('has no handle and no placeholder when the dashboard is not being edited', () => {
    renderWidget(false);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('widget-placeholder-stats')).not.toBeInTheDocument();
  });
});
