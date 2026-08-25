'use client';

import {
  closestCenter,
  DndContext,
  type DragEndEvent,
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
import { IconCheck, IconEdit, IconRotateClockwise } from '@tabler/icons-react';
import { useState } from 'react';

import { SortableWidget } from '@/components/dashboard/sortable-widget';
import { WIDGET_REGISTRY, type WidgetId } from '@/components/dashboard/widget-registry';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { useDashboardLayout } from '@/hooks/use-dashboard-layout';

export default function DashboardPage() {
  const { layout, updateLayout, resetLayout, isLoaded } = useDashboardLayout();
  const [isEditing, setIsEditing] = useState(false);

  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    })
  );

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;

    if (over && active.id !== over.id) {
      const oldIndex = layout.indexOf(active.id as WidgetId);
      const newIndex = layout.indexOf(over.id as WidgetId);

      updateLayout(arrayMove(layout, oldIndex, newIndex));
    }
  }

  if (!isLoaded) {
    return <PageContainer>Loading dashboard…</PageContainer>;
  }

  return (
    <PageContainer className="space-y-4">
      {/* No cta: the dashboard is where you look, not where you do something. */}
      <PageHeader
        title="Dashboard"
        description="This workspace at a glance — recent activity, usage and totals."
        actions={
          <>
            {isEditing && (
              <Button variant="outline" size="sm" onClick={resetLayout}>
                <IconRotateClockwise className="mr-2 h-4 w-4" />
                Reset Layout
              </Button>
            )}
            <Button
              variant={isEditing ? 'default' : 'outline'}
              size="sm"
              onClick={() => setIsEditing(!isEditing)}
            >
              {isEditing ? (
                <>
                  <IconCheck className="mr-2 h-4 w-4" />
                  Done Editing
                </>
              ) : (
                <>
                  <IconEdit className="mr-2 h-4 w-4" />
                  Customize
                </>
              )}
            </Button>
          </>
        }
      />

      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
        <SortableContext items={layout} strategy={rectSortingStrategy}>
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-7">
            {layout.map((widgetId) => {
              const widget = WIDGET_REGISTRY[widgetId];
              if (!widget) return null;

              const Component = widget.component;

              return (
                <SortableWidget
                  key={widgetId}
                  id={widgetId}
                  isEditing={isEditing}
                  className={widget.defaultColSpan}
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
      </DndContext>
    </PageContainer>
  );
}
