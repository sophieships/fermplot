import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { MetricPresetControl } from '../metric-preset-control';

it('explains why an unavailable preset cannot be selected', async () => {
  const user = userEvent.setup();
  const changePreset = vi.fn();
  render(
    <MetricPresetControl
      preset="growth"
      availableCodes={['od_600', 'ph']}
      onPresetChange={changePreset}
    />
  );

  const metabolites = screen.getByRole('radio', { name: 'Metabolites' });
  expect(metabolites).toBeDisabled();
  expect(metabolites).toHaveAccessibleDescription('No metrics from this preset are available.');
  await user.hover(metabolites);
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'No metrics from this preset are available.'
  );
  await user.click(metabolites);

  expect(changePreset).not.toHaveBeenCalled();
  expect(screen.getByRole('radio', { name: 'Growth' })).toBeChecked();
});
