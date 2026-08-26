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
 * What the pagination footer needs on the column's right for Previous and Next: the two
 * buttons (84 and 56), their gap (10), the card's padding (12) and its border (1) — 163
 * measured, rounded onto the 4px grid.
 *
 * The selection bar floats centred over the footer with the footer's two halves either
 * side of it, so it fits only where the column holds the bar plus this on the right and,
 * being centred, the same again on the left; any less and the bar lands on Previous,
 * which is then unreachable until the selection is cleared (#570). The bar's own width is
 * measured, not assumed: it grows with Archive and with every digit in the count. The
 * footer's *text* ("Showing…", "Page N of M") may still sit under a floating bar; that
 * is the design's own bar at the spec's 1024 frame, whose 920 column already does so.
 * Today's 1024 (710 beside the expanded sidebar) docks until the icon rail (#577) gives
 * it the spec's column.
 */
export const FOOTER_CONTROLS_WIDTH = 164;
