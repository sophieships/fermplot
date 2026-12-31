import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import { expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { SaveEvidenceDialog } from '../components/save-evidence-dialog';

type Handoff = NonNullable<ReturnType<ComponentProps<typeof SaveEvidenceDialog>['build']>>;

const draft: Handoff['draft'] = { kind: 'markdown:v1', title: 'Titer', blocks: [], citations: [] };
const summary = { runs: ['A', 'B'], metrics: ['Titer'], alignment: 'Clock time', window: null };

// Each form loads once per file, so each case must stay the only one that opens its form.
it.each<{ form: string; summary: Handoff['summary']; role: string; name: string }>([
  { form: 'view', summary, role: 'textbox', name: 'Title' },
  { form: 'editor', summary: null, role: 'combobox', name: 'Kind' },
])(
  'focuses the first control of the $form form on first use and on reopening',
  async ({ summary, role, name }) => {
    const api = stubApiFetch();
    api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
    const user = userEvent.setup();
    await renderWithProviders(
      <SaveEvidenceDialog build={() => ({ draft, summary, refusals: [] })} />,
      {
        auth: { role: 'technician' },
      }
    );
    const trigger = screen.getByRole('button', { name: 'Save as artifact' });

    for (const title of ['First use', 'Reopened']) {
      await user.click(trigger);
      const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
      const first = await dialog.findByRole(role, { name });
      await waitFor(() => expect(first).toHaveFocus());

      if (role === 'textbox') {
        await user.keyboard(title);
        expect(first).toHaveValue(title);
      }
      await user.click(dialog.getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(trigger).toHaveFocus());
    }
  }
);
