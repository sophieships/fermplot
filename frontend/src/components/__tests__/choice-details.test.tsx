import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { ChoiceDetails } from '../choice-details';

it('shows a test level supplied without power', async () => {
  render(
    <ChoiceDetails
      choices={[
        {
          key: 'effects_test_level_and_power',
          value: { test_level: 0.05 },
          origin: { kind: 'convention', version: 1 },
          non_default: false,
        },
      ]}
    />
  );

  await userEvent.click(screen.getByText('Choices'));

  expect(screen.getByText('5% test level')).toBeVisible();
});
