'use client';

import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { IconGripVertical } from '@tabler/icons-react';
import { cn } from '@/lib/utils';

const HANDLE_CLASS =
  'flex w-full items-center justify-center rounded-md border border-dashed py-1 text-muted-foreground';

interface SortableWidgetProps {
  id: string;
  title: string;
  children: React.ReactNode;
  isEditing: boolean;
  className?: string;
}

export function SortableWidget({
  id,
  title,
  children,
  isEditing,
  className,
}: SortableWidgetProps): React.ReactElement {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id,
  });

  const style = {
    // CSS.Translate, not CSS.Transform: the sorting strategy also returns the scale between
    // two widgets of different sizes, which squashed the moving widget flat (#903).
    transform: CSS.Translate.toString(transform),
    transition,
  };

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn('relative flex min-w-0 flex-col', isDragging && 'z-10', className)}
      data-testid={`widget-${id}`}
    >
      <div className={cn('flex min-w-0 flex-1 flex-col gap-2', isDragging && 'invisible')}>
        {isEditing && (
          <button
            type="button"
            className={cn(HANDLE_CLASS, 'cursor-grab hover:bg-muted active:cursor-grabbing')}
            {...attributes}
            {...listeners}
          >
            <IconGripVertical className="h-4 w-4" aria-hidden="true" />
            <span className="sr-only">Move {title}</span>
          </button>
        )}
        {children}
      </div>
      {isDragging && (
        <div
          data-testid={`widget-placeholder-${id}`}
          className="border-primary bg-primary/5 pointer-events-none absolute inset-0 rounded-xl border-2 border-dashed"
        />
      )}
    </div>
  );
}

/** The dragged widget as `DragOverlay` draws it: real size, no sorting transform. */
export function WidgetDragPreview({ children }: { children: React.ReactNode }): React.ReactElement {
  return (
    <div className="flex h-full w-full cursor-grabbing flex-col gap-2 opacity-95">
      <div className={cn(HANDLE_CLASS, 'bg-muted')}>
        <IconGripVertical className="h-4 w-4" aria-hidden="true" />
      </div>
      {children}
    </div>
  );
}
