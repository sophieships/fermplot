'use client';

import {
  closestCenter,
  DndContext,
  type DragEndEvent,
  PointerSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  arrayMove,
  SortableContext,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { IconGripVertical, IconPlus, IconX } from '@tabler/icons-react';
import { type KeyboardEvent, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import type { SubMetric } from '@/lib/validation/metrics.schema';

interface SubMetricsEditorProps {
  value: SubMetric[];
  onChange: (subMetrics: SubMetric[]) => void;
}

interface SortableItemProps {
  subMetric: SubMetric;
  onRemove: () => void;
}

function SortableItem({ subMetric, onRemove }: SortableItemProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: subMetric.code,
  });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn(
        'flex items-center gap-2 rounded-md border bg-card p-3',
        isDragging && 'opacity-50'
      )}
    >
      <button
        type="button"
        className="cursor-grab touch-none active:cursor-grabbing"
        {...attributes}
        {...listeners}
      >
        <IconGripVertical className="h-5 w-5 text-muted-foreground" />
      </button>
      <div className="flex-1">
        <span className="font-medium">{subMetric.display_name}</span>
        <span className="ml-2 text-sm text-muted-foreground">({subMetric.code})</span>
      </div>
      <Button type="button" variant="ghost" size="icon" onClick={onRemove}>
        <IconX className="h-4 w-4" />
      </Button>
    </div>
  );
}

export function SubMetricsEditor({ value, onChange }: SubMetricsEditorProps) {
  const [code, setCode] = useState('');
  const [displayName, setDisplayName] = useState('');

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 8,
      },
    })
  );

  const handleAdd = () => {
    const trimmedCode = code.trim();
    const trimmedDisplayName = displayName.trim();

    if (trimmedCode && trimmedDisplayName) {
      const exists = value.some((sm) => sm.code === trimmedCode);
      if (!exists) {
        const newSubMetric: SubMetric = {
          code: trimmedCode,
          display_name: trimmedDisplayName,
          priority: value.length,
        };
        onChange([...value, newSubMetric]);
        setCode('');
        setDisplayName('');
      }
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleAdd();
    }
  };

  const handleRemove = (codeToRemove: string) => {
    const filtered = value.filter((sm) => sm.code !== codeToRemove);
    const reindexed = filtered.map((sm, index) => ({
      ...sm,
      priority: index,
    }));
    onChange(reindexed);
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;

    if (over && active.id !== over.id) {
      const oldIndex = value.findIndex((sm) => sm.code === active.id);
      const newIndex = value.findIndex((sm) => sm.code === over.id);

      const reordered = arrayMove(value, oldIndex, newIndex);
      const reindexed = reordered.map((sm, index) => ({
        ...sm,
        priority: index,
      }));
      onChange(reindexed);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <Input
          type="text"
          placeholder="Code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          onKeyDown={handleKeyDown}
          className="flex-1"
        />
        <Input
          type="text"
          placeholder="Display name"
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          onKeyDown={handleKeyDown}
          className="flex-1"
        />
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={handleAdd}
          disabled={!code.trim() || !displayName.trim()}
        >
          <IconPlus className="h-4 w-4" />
        </Button>
      </div>

      {value.length > 0 && (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
          <SortableContext
            items={value.map((sm) => sm.code)}
            strategy={verticalListSortingStrategy}
          >
            <div className="space-y-2">
              {value.map((subMetric) => (
                <SortableItem
                  key={subMetric.code}
                  subMetric={subMetric}
                  onRemove={() => handleRemove(subMetric.code)}
                />
              ))}
            </div>
          </SortableContext>
        </DndContext>
      )}
    </div>
  );
}
