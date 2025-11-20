"use client"

import { useState } from "react"
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  DragEndEvent,
} from "@dnd-kit/core"
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  rectSortingStrategy,
} from "@dnd-kit/sortable"
import { IconCheck, IconEdit, IconRotateClockwise } from "@tabler/icons-react"

import { Button } from "@/components/ui/button"
import { WIDGET_REGISTRY, WidgetId } from "@/components/dashboard/widget-registry"
import { SortableWidget } from "@/components/dashboard/sortable-widget"
import { useDashboardLayout } from "@/hooks/use-dashboard-layout"

export default function DashboardPage() {
  const { layout, updateLayout, resetLayout, isLoaded } = useDashboardLayout()
  const [isEditing, setIsEditing] = useState(false)

  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    })
  )

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event

    if (over && active.id !== over.id) {
      const oldIndex = layout.indexOf(active.id as WidgetId)
      const newIndex = layout.indexOf(over.id as WidgetId)
      
      updateLayout(arrayMove(layout, oldIndex, newIndex))
    }
  }

  // Prevent hydration mismatch by waiting for client load
  if (!isLoaded) {
    return <div className="p-8">Loading dashboard...</div>
  }

  return (
    <div className="flex-1 space-y-4 p-4 md:p-8 pt-6">
      <div className="flex items-center justify-between space-y-2">
        <h2 className="text-3xl font-bold tracking-tight">Dashboard</h2>
        <div className="flex items-center gap-2">
          {isEditing && (
             <Button variant="outline" size="sm" onClick={resetLayout}>
               <IconRotateClockwise className="mr-2 h-4 w-4" />
               Reset Layout
             </Button>
          )}
          <Button
            variant={isEditing ? "default" : "outline"}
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
        </div>
      </div>

      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragEnd={handleDragEnd}
      >
        <SortableContext items={layout} strategy={rectSortingStrategy}>
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-7">
            {layout.map((widgetId) => {
              const widget = WIDGET_REGISTRY[widgetId]
              if (!widget) return null
              
              const Component = widget.component
              
              return (
                <SortableWidget
                  key={widgetId}
                  id={widgetId}
                  isEditing={isEditing}
                  className={widget.defaultColSpan}
                >
                  <Component />
                </SortableWidget>
              )
            })}
          </div>
        </SortableContext>
      </DndContext>
    </div>
  )
}
