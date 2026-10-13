'use client';

import {
  closestCenter,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  arrayMove,
  rectSortingStrategy,
  SortableContext,
  sortableKeyboardCoordinates,
} from '@dnd-kit/sortable';
import { IconCheck, IconEdit, IconRotateClockwise, IconX } from '@tabler/icons-react';
import { useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { restrictToBounds } from '@/features/dashboard/components/drag-bounds';
import { SortableWidget, WidgetDragPreview } from '@/features/dashboard/components/sortable-widget';
import {
  WIDGET_REGISTRY,
  WIDGET_WIDTH_CLASS,
  type WidgetId,
} from '@/features/dashboard/components/widget-registry';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { useDashboardLayout } from '@/features/dashboard/hooks/use-dashboard-layout';

export default function DashboardPage() {
  const {
    layout,
    updateLayout,
    resetLayout,
    isLoaded,
    isEditing,
    beginEditing,
    cancelEditing,
    finishEditing,
  } = useDashboardLayout();
  const [activeId, setActiveId] = useState<WidgetId | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const boundsRef = useRef<DOMRect | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    })
  );

  const modifiers = useMemo(() => [restrictToBounds(() => boundsRef.current)], []);

  function handleDragStart(event: DragStartEvent) {
    boundsRef.current = gridRef.current?.getBoundingClientRect() ?? null;
    setActiveId(event.active.id as WidgetId);
  }

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    setActiveId(null);

    if (over && active.id !== over.id) {
      const oldIndex = layout.indexOf(active.id as WidgetId);
      const newIndex = layout.indexOf(over.id as WidgetId);

      updateLayout(arrayMove(layout, oldIndex, newIndex));
    }
  }

  function handleReset() {
    const previous = layout;
    resetLayout();
    toast('Layout reset', {
      action: { label: 'Undo', onClick: () => updateLayout(previous) },
    });
  }

  if (!isLoaded) {
    return <PageContainer>Loading dashboard…</PageContainer>;
  }

  const activeWidget = activeId ? WIDGET_REGISTRY[activeId] : null;
  const ActiveComponent = activeWidget?.component;

  return (
    <PageContainer className="space-y-4">
      <PageHeader
        title="Dashboard"
        actions={
          isEditing ? (
            <>
              <Button variant="outline" size="sm" onClick={handleReset}>
                <IconRotateClockwise className="mr-2 h-4 w-4" />
                Reset layout
              </Button>
              <Button variant="outline" size="sm" onClick={cancelEditing}>
                <IconX className="mr-2 h-4 w-4" />
                Cancel
              </Button>
              <Button variant="default" size="sm" onClick={finishEditing}>
                <IconCheck className="mr-2 h-4 w-4" />
                Done
              </Button>
            </>
          ) : (
            <Button variant="outline" size="sm" onClick={beginEditing}>
              <IconEdit className="mr-2 h-4 w-4" />
              Customize
            </Button>
          )
        }
      />

      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        modifiers={modifiers}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
        onDragCancel={() => setActiveId(null)}
      >
        <SortableContext items={layout} strategy={rectSortingStrategy}>
          <div ref={gridRef} className="flex flex-wrap gap-4">
            {layout.map((widgetId) => {
              const widget = WIDGET_REGISTRY[widgetId];
              if (!widget) return null;

              const Component = widget.component;

              return (
                <SortableWidget
                  key={widgetId}
                  id={widgetId}
                  title={widget.title}
                  isEditing={isEditing}
                  className={WIDGET_WIDTH_CLASS[widget.width]}
                >
                  <FeatureErrorBoundary
                    featureName={widget.title}
                    minHeightClassName="min-h-[220px]"
                  >
                    <Component />
                  </FeatureErrorBoundary>
                </SortableWidget>
              );
            })}
          </div>
        </SortableContext>
        <DragOverlay>
          {ActiveComponent ? (
            <WidgetDragPreview>
              <ActiveComponent />
            </WidgetDragPreview>
          ) : null}
        </DragOverlay>
      </DndContext>
    </PageContainer>
  );
}
