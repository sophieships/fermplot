import type { ClientRect, Modifier } from '@dnd-kit/core';
import type { Transform } from '@dnd-kit/utilities';

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

/** The translation of `node` limited to the offsets that keep it inside `bounds`. */
export function clampTransformToBounds(
  transform: Transform,
  node: ClientRect,
  bounds: ClientRect
): Transform {
  return {
    ...transform,
    x: clamp(transform.x, bounds.left - node.left, bounds.right - node.right),
    y: clamp(transform.y, bounds.top - node.top, bounds.bottom - node.bottom),
  };
}

/**
 * Keeps the dragged widget inside the rectangle `getBounds` returns, so it cannot cover
 * the page header and its controls.
 */
export function restrictToBounds(getBounds: () => ClientRect | null): Modifier {
  return ({ draggingNodeRect, transform }) => {
    const bounds = getBounds();
    if (!draggingNodeRect || !bounds) return transform;
    return clampTransformToBounds(transform, draggingNodeRect, bounds);
  };
}
