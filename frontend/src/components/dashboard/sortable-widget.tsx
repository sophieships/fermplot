"use client"

import { useSortable } from "@dnd-kit/sortable"
import { CSS } from "@dnd-kit/utilities"
import { IconGripVertical } from "@tabler/icons-react"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"

interface SortableWidgetProps {
  id: string
  children: React.ReactNode
  isEditing: boolean
  className?: string
}

export function SortableWidget({ id, children, isEditing, className }: SortableWidgetProps) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id })

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    zIndex: isDragging ? 50 : 'auto',
    position: isDragging ? 'relative' as const : undefined,
  }

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn("relative group", className, isDragging && "opacity-50")}
    >
      {/* Drag Handle Overlay */}
      {isEditing && (
        <div className="absolute top-2 right-2 z-10">
           <Button
            variant="ghost"
            size="icon"
            className="cursor-grab active:cursor-grabbing bg-background/80 backdrop-blur-sm shadow-sm hover:bg-background"
            {...attributes}
            {...listeners}
          >
            <IconGripVertical className="h-4 w-4" />
            <span className="sr-only">Drag widget</span>
          </Button>
        </div>
      )}
      {children}
    </div>
  )
}

