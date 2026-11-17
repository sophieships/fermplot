import { screen } from '@testing-library/react';
import type userEvent from '@testing-library/user-event';

// The design-system Select (Radix) calls these while opening; happy-dom does not implement them.
if (typeof Element !== 'undefined') {
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.scrollIntoView ??= () => undefined;
}

/** Open a design-system Select and pick the option with this accessible name. */
export async function chooseOption(
  trigger: HTMLElement,
  name: string | RegExp,
  user: ReturnType<typeof userEvent.setup> | typeof userEvent
): Promise<void> {
  await user.click(trigger);
  await user.click(await screen.findByRole('option', { name }));
}
