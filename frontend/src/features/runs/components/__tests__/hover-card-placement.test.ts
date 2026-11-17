import { describe, expect, it } from 'vitest';
import { hoverCardPlacement } from '../metric-hover-card';

const DESKTOP = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };

describe('hoverCardPlacement', () => {
  it('sits below and to the right of the pointer when it fits', () => {
    expect(hoverCardPlacement({ x: 100, y: 100 }, { width: 304, height: 400 }, DESKTOP)).toEqual({
      left: 112,
      top: 112,
    });
  });

  it('flips above the pointer near the bottom of the window', () => {
    expect(hoverCardPlacement({ x: 100, y: 800 }, { width: 304, height: 400 }, DESKTOP)).toEqual({
      left: 112,
      top: 388,
    });
  });

  it('flips left of the pointer near the right edge', () => {
    expect(hoverCardPlacement({ x: 1300, y: 100 }, { width: 304, height: 400 }, DESKTOP)).toEqual({
      left: 984,
      top: 112,
    });
  });

  it('shifts a card that fits neither side until it is inside the window', () => {
    expect(hoverCardPlacement({ x: 200, y: 400 }, { width: 360, height: 700 }, PHONE)).toEqual({
      left: 22,
      top: 136,
    });
  });

  it('stays inside the hovered column when the column is wide enough', () => {
    const column = { left: 0, right: 700 };
    expect(
      hoverCardPlacement({ x: 500, y: 100, column }, { width: 360, height: 300 }, DESKTOP)
    ).toEqual({ left: 128, top: 112 });
  });

  it('uses the whole window when the column is narrower than the card', () => {
    const column = { left: 400, right: 600 };
    expect(
      hoverCardPlacement({ x: 500, y: 100, column }, { width: 360, height: 300 }, DESKTOP)
    ).toEqual({ left: 512, top: 112 });
  });
});
