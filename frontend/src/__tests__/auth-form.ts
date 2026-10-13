import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { useCurrentUser } from '@/providers/auth-provider';

export const signIn = vi.fn();

export function mockCurrentUser(fields: Partial<ReturnType<typeof useCurrentUser>> = {}): void {
  vi.mocked(useCurrentUser).mockReturnValue({ signIn, ...fields } as ReturnType<
    typeof useCurrentUser
  >);
}

export async function submitPasswords(
  button: string,
  password: string,
  confirm = password
): Promise<void> {
  await userEvent.type(screen.getByLabelText('Password'), password);
  await userEvent.type(screen.getByLabelText('Confirm password'), confirm);
  await userEvent.click(screen.getByRole('button', { name: button }));
}
