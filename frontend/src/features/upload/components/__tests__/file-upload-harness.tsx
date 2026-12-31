import { act, fireEvent, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { vi } from 'vitest';
import { renderApp } from '@/__tests__/test-app';
import type { TestAuth } from '@/__tests__/test-auth';
import { settle } from '../../__tests__/upload-api';
import FileUpload from '../file-upload';

export const SCOPE = 'user:workspace';

export function textFile(name = 'data.csv', bytes = 'a,b\n1,2', lastModified = 1234): File {
  return new File([bytes], name, { type: 'text/csv', lastModified });
}

/** Picks `files` in the file input, and returns the `File` objects the page was given. */
export async function selectFiles(...files: (File | string)[]): Promise<File[]> {
  const selected = files.map((file) => (typeof file === 'string' ? textFile(file) : file));
  fireEvent.change(screen.getByLabelText('Browse for files'), {
    target: { files: selected },
  });
  await settle();
  await act(() => vi.dynamicImportSettled());
  return selected;
}

export async function renderUpload(
  props: ComponentProps<typeof FileUpload> = {},
  auth: TestAuth = { scopeKey: SCOPE }
) {
  const view = await renderApp(<FileUpload scopeKey={SCOPE} {...props} />, { auth });
  await settle();
  return {
    ...view,
    update: (next: ComponentProps<typeof FileUpload>) =>
      view.rerender(<FileUpload scopeKey={SCOPE} {...next} />),
  };
}

export async function press(name: string): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name }));
  await settle();
}

export const readAs = () => screen.getByRole('combobox', { name: 'Read file as' });
export const uploadButton = () => screen.getByRole('button', { name: 'Upload' });
