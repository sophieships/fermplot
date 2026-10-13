import { describe, expect, it } from 'vitest';
import { clampTransformToBounds } from '../drag-bounds';

const bounds = { top: 100, left: 0, right: 1000, bottom: 900, width: 1000, height: 800 };
const node = { top: 200, left: 100, right: 500, bottom: 400, width: 400, height: 200 };
const transform = { x: 0, y: 0, scaleX: 1, scaleY: 1 };

describe('clampTransformToBounds', () => {
  it('leaves a translation that keeps the node inside the bounds', () => {
    expect(clampTransformToBounds({ ...transform, x: 120, y: 60 }, node, bounds)).toEqual({
      x: 120,
      y: 60,
      scaleX: 1,
      scaleY: 1,
    });
  });

  it('stops the node at the top and left edges', () => {
    expect(clampTransformToBounds({ ...transform, x: -400, y: -500 }, node, bounds)).toMatchObject({
      x: -100,
      y: -100,
    });
  });

  it('stops the node at the right and bottom edges', () => {
    expect(clampTransformToBounds({ ...transform, x: 900, y: 900 }, node, bounds)).toMatchObject({
      x: 500,
      y: 500,
    });
  });

  it('keeps the scale it was given', () => {
    expect(clampTransformToBounds({ x: 0, y: 0, scaleX: 0.5, scaleY: 2 }, node, bounds)).toEqual({
      x: 0,
      y: 0,
      scaleX: 0.5,
      scaleY: 2,
    });
  });
});
