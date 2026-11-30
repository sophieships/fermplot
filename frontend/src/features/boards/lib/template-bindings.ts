import { idList } from '@/features/artifacts/lib/artifact-drafts';
import type { TemplateRead, TemplateSlotRead } from '@/lib/api/endpoints/boards';
import {
  type TemplateBindings,
  TemplateBindingsSchema,
} from '@/lib/validation/artifact-templates.schema';
import { SLOT_LABELS } from './board-display';

export type SlotValues = Record<string, string>;

export type BindingResult =
  | { complete: true; bindings: TemplateBindings }
  | { complete: false; errors: string[] };

const LIST_SLOTS = new Set(['run_ids', 'acquisition_ids']);

export function isListSlot(slot: TemplateSlotRead): boolean {
  return LIST_SLOTS.has(slot.slot_type);
}

export function emptyValues(template: TemplateRead): SlotValues {
  return Object.fromEntries(template.slots.map((slot) => [slot.name, '']));
}

function slotLabel(slot: TemplateSlotRead): string {
  return SLOT_LABELS[slot.slot_type];
}

/**
 * A complete binding for exactly the slots this template declares, or the reasons it is
 * not complete. A slot the template does not declare is never sent, because supplying
 * one is refused as `template_slot_unknown`.
 */
export function buildBindings(template: TemplateRead, values: SlotValues): BindingResult {
  const errors: string[] = [];
  const supplied: Record<string, unknown> = {};

  for (const slot of template.slots) {
    if (!Object.hasOwn(SLOT_LABELS, slot.slot_type)) {
      errors.push('Unsupported binding slot.');
      continue;
    }
    const raw = (values[slot.name] ?? '').trim();
    if (isListSlot(slot)) {
      const ids = idList(raw);
      if (ids.length === 0) {
        if (slot.required) errors.push(`${slotLabel(slot)}: this template needs a selection.`);
        continue;
      }
      if (slot.minimum !== null && ids.length < slot.minimum) {
        errors.push(
          `${slotLabel(slot)}: at least ${slot.minimum} are needed; ${ids.length} given.`
        );
      }
      if (slot.maximum !== null && ids.length > slot.maximum) {
        errors.push(
          `${slotLabel(slot)}: at most ${slot.maximum} are allowed; ${ids.length} given.`
        );
      }
      supplied[slot.name] = ids;
      continue;
    }
    if (raw === '') {
      if (slot.required) errors.push(`${slotLabel(slot)}: this template needs a value.`);
      continue;
    }
    supplied[slot.name] = raw;
  }

  if (errors.length > 0) return { complete: false, errors };

  const parsed = TemplateBindingsSchema.safeParse(supplied);
  if (!parsed.success) {
    return {
      complete: false,
      errors: parsed.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`),
    };
  }
  return { complete: true, bindings: parsed.data };
}
