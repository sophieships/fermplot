/**
 * Where the runs list's two responsive decisions are made — by the container, not the
 * viewport. Beside the expanded sidebar an 800px viewport leaves the content column 500
 * wide, narrower than a 767px viewport leaves it once the sidebar has left the page, so a
 * rule keyed off the viewport served the widest layout to the narrowest column (#570).
 */

/**
 * Below this the table drops its trend column.
 *
 * The spec draws the trend at 1024, where its content column is 920 beside an icon rail
 * (today's expanded 256px sidebar leaves 710 — #577), and drops it at 375, where the
 * column is 343. 640 is `sm`, the product's own step below its 768 mobile breakpoint:
 * every phone column is under it, both readings of 1024 are over it.
 */
export const NARROW_CONTAINER_WIDTH = 640;

/**
 * Below this the selection bar docks under the table instead of floating over it.
 *
 * Floating, the bar is centred over the pagination footer with the footer's two halves
 * either side of it. The narrowest column the spec floats it in is 1024's 920; in
 * anything narrower a 527px bar (638 with Archive) lands on "Page N of M" and then on
 * Previous, which is unreachable until the selection is cleared (#570). So the bar floats
 * only where the design showed it floating.
 */
export const FLOATING_BAR_MIN_COLUMN_WIDTH = 920;
