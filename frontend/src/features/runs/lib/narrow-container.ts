// Measured on the container, not the viewport: beside the expanded sidebar an 800px
// viewport leaves the column 500 wide, narrower than a 767px viewport does (#570). 640 is
// `sm`: every phone column is under it, both readings of 1024 are over it.
export const NARROW_CONTAINER_WIDTH = 640;

// Previous and Next (84 + 56), their gap (10), the card's padding (12) and border (1): 163,
// rounded onto the 4px grid. The floating bar needs this free on both sides or it lands on
// Previous, which is then unreachable until the selection is cleared (#570).
export const FOOTER_CONTROLS_WIDTH = 164;
