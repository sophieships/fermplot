import { screen } from '@testing-library/react';
import type userEvent from '@testing-library/user-event';

/** Open a design-system Select and pick the option with this accessible name. */
export async function chooseOption(
  trigger: HTMLElement,
  name: string | RegExp,
  user: ReturnType<typeof userEvent.setup> | typeof userEvent
): Promise<void> {
  await user.click(trigger);
  await user.click(await screen.findByRole('option', { name }));
}
