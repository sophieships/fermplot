/**
 * Where the runs list stops being the desktop table.
 *
 * The spec draws the trend column at 1024, where the content column is 710 beside the
 * expanded sidebar, and drops it at 375, where the column is 343. Between those two the
 * viewport is a poor proxy for the column: at 769 the sidebar is back and the column is
 * 471 — narrower than at 767, where the sidebar has already left the page — so a rule
 * keyed off the viewport served the widest table to the narrowest column (#570). The
 * question is asked of the container instead. 640 is `sm`, the product's own step below
 * its 768 mobile breakpoint: every phone column is under it, 1024's 710 is over it.
 */
export const NARROW_CONTAINER_WIDTH = 640;

/**
 * Whether a container of `width` gets the phone layout — deferring to `fallback`, the
 * viewport's answer, until the container has been measured.
 */
export function isNarrowContainer(width: number | undefined, fallback: boolean): boolean {
  return width === undefined ? fallback : width < NARROW_CONTAINER_WIDTH;
}
