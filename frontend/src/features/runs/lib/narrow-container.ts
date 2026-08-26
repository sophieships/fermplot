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

/** The bar at its widest: count, Compare, Export CSV, Archive and Clear, measured at 1440. */
const MAX_SELECTION_BAR_WIDTH = 638;

/** Previous and Next with their gap and the card's padding, measured at 1440. */
const FOOTER_CONTROLS_WIDTH = 160;

/**
 * Below this the selection bar docks under the table instead of floating over it.
 *
 * Floating, the bar is centred over the pagination footer with the footer's two halves
 * either side of it, so the column has to hold the widest bar plus the paging controls on
 * its right — any less and the bar lands on Previous, which is then unreachable until the
 * selection is cleared (#570). The footer's *text* ("Showing…", "Page N of M") may still
 * sit under the bar above this width; that is the design's own floating bar at the spec's
 * 1024 frame, whose 920 column already does so. Today's 1024 (710 beside the expanded
 * sidebar) docks until the icon rail (#577) gives it the spec's column.
 */
export const FLOATING_BAR_MIN_COLUMN_WIDTH = MAX_SELECTION_BAR_WIDTH + 2 * FOOTER_CONTROLS_WIDTH;
