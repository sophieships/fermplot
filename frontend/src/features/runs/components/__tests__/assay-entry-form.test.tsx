import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  assayPosted,
  chooseAnalyte,
  chooseUnit,
  fillRequiredFields,
  openAnalytes,
  renderForm,
  SAMPLE_ID,
  SAMPLE_RESULTS,
  SAMPLES,
  save,
  serveCommands,
  unitsResponse,
} from './assay-entry-form-fixtures';

const METRICS = '/api/metrics';

const catalogueMetric = (code: string, displayName: string, alternative_names: string[] = []) =>
  metricFixture(code, displayName, { alternative_names, measurement_category: 'offline_assay' });

// 200 metrics sort before Optical Density, so it is the 201st and on no first page.
const largeCatalogue = [
  ...Array.from({ length: 200 }, (_, index) =>
    catalogueMetric(`analyte_${index + 1}`, `Analyte ${String(index + 1).padStart(3, '0')}`)
  ),
  catalogueMetric('optical_density', 'Optical Density', ['OD600', 'OD 600']),
];

let api: ApiFetchStub;
beforeEach(() => {
  api = serveCommands();
});

const typeInto = (label: string, text: string) =>
  userEvent.type(screen.getByLabelText(label), text);

describe('the analyte catalogue', () => {
  const lastSearch = () => Object.fromEntries(api.lastRequest('get', METRICS).query);

  beforeEach(() =>
    api.on('get', METRICS, ({ query }) => {
      const needle = query.get('search')?.toLowerCase() ?? '';
      const [offset, limit] = [Number(query.get('offset')), Number(query.get('limit') ?? 50)];
      const matches = largeCatalogue.filter(({ display_name, code, alternative_names }) =>
        [display_name, code, ...alternative_names].some((name) =>
          name.toLowerCase().includes(needle)
        )
      );
      const metrics = matches.slice(offset, offset + limit);
      return { total: matches.length, limit, offset, metrics };
    })
  );

  it('finds a metric past the first page by typing its name', async () => {
    await renderForm();

    await userEvent.click(screen.getByLabelText('Analyte'));
    expect(await screen.findAllByRole('option')).toHaveLength(50);
    expect(screen.queryByRole('option', { name: /^Optical Density/ })).not.toBeInTheDocument();
    await typeInto('Search metrics', 'optical');
    await chooseAnalyte('Optical Density');

    expect(screen.getByLabelText('Analyte')).toHaveTextContent('Optical Density');
  });

  it('pages the settled search and announces the highlighted analyte', async () => {
    await renderForm();

    await userEvent.click(screen.getByLabelText('Analyte'));
    expect(await screen.findAllByRole('option')).toHaveLength(50);
    const search = screen.getByLabelText('Search metrics');
    await userEvent.type(search, 'od6');
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1));
    expect(screen.queryByRole('navigation', { name: 'Metric pages' })).not.toBeInTheDocument();

    await userEvent.clear(search);
    await userEvent.type(search, 'analyte');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('option', { name: /^Analyte 051/ })).toBeInTheDocument();
    expect(lastSearch()).toMatchObject({ search: 'analyte', offset: '50' });

    search.focus();
    await userEvent.keyboard('{ArrowDown}');
    const active = search.getAttribute('aria-activedescendant');
    expect(active && document.getElementById(active)).toHaveAccessibleName(/^Analyte 052/);
  });

  it('finds a metric by an alternative name and posts its code', async () => {
    await renderForm();

    await typeInto('Sample code', 'S-004');
    await typeInto('Sample time (h)', '12');
    await userEvent.click(screen.getByLabelText('Analyte'));
    await typeInto('Search metrics', 'OD600');
    await waitFor(() => expect(lastSearch()).toMatchObject({ search: 'OD600', offset: '0' }));
    await chooseAnalyte('Optical Density');
    await typeInto('Value', '3.1');
    await chooseUnit('1');
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(assayPosted(api)).toEqual([
      SAMPLE_ID,
      {
        measurement_type_code: 'optical_density',
        unit_symbol: '1',
        value_numeric: 3.1,
        quality: 'good',
      },
    ]);
  });
});

describe('the unit', () => {
  it('defaults to the analyte canonical unit and lists the catalogue', async () => {
    await renderForm();
    await openAnalytes();
    await chooseAnalyte('Glucose');

    await waitFor(() => expect(screen.getByLabelText('Unit')).toHaveTextContent('g/L'));
    await userEvent.click(screen.getByLabelText('Unit'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      '%',
      '1',
      'g/L (canonical)',
    ]);
  });

  it('reports a failed catalogue and loads it on retry', async () => {
    api.on('get', '/api/units', refusal(500, 'units offline'));
    await renderForm();

    expect(await screen.findByText('units offline')).toBeInTheDocument();
    api.on('get', '/api/units', unitsResponse);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await openAnalytes();
    await chooseAnalyte('Glucose');

    await waitFor(() => expect(screen.getByLabelText('Unit')).toHaveTextContent('g/L'));
    expect(screen.queryByText('units offline')).not.toBeInTheDocument();
  });

  it('is dropped when the analyte changes, then posted with a time-series metric', async () => {
    await renderForm();

    await openAnalytes();
    await chooseAnalyte('Glucose');
    await chooseUnit('1');
    expect(screen.getByLabelText('Unit')).toHaveTextContent('1');

    await openAnalytes();
    await chooseAnalyte('Dissolved Oxygen');
    await typeInto('Sample code', 'S-003');
    await typeInto('Sample time (h)', '6');
    await typeInto('Value', '41');
    await save();
    expect(await screen.findByText('Select a unit.')).toBeInTheDocument();
    expect(api.requestsTo('post', SAMPLES)).toHaveLength(0);

    await chooseUnit('%');
    await save();
    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(assayPosted(api)).toEqual([
      SAMPLE_ID,
      { measurement_type_code: 'do_percent', unit_symbol: '%', value_numeric: 41, quality: 'good' },
    ]);
  });
});

describe('saving', () => {
  it('names the technician role when the workspace refuses the entry', async () => {
    api.on('post', SAMPLES, refusal(403, { code: 'workspace_permission_denied' }));
    await renderForm();

    await fillRequiredFields();
    await save();

    expect(
      await screen.findByText('Entering assay results needs the technician role in this workspace.')
    ).toBeInTheDocument();
    expect(api.requestsTo('post', SAMPLE_RESULTS)).toHaveLength(0);
  });

  it('refuses a missing sample code and a non-positive dilution before sending anything', async () => {
    await renderForm();
    await save();
    expect(await screen.findByText('Sample code is required.')).toBeInTheDocument();

    await fillRequiredFields();
    await typeInto('Dilution factor (optional)', '0');
    await save();
    expect(
      await screen.findByText('Dilution factor must be a positive number.')
    ).toBeInTheDocument();
    expect(api.requests.filter(({ method }) => method === 'post')).toHaveLength(0);
  });

  it('sends the optional fields, then clears the value but keeps the sample', async () => {
    await renderForm();

    await fillRequiredFields();
    await typeInto('Method (optional)', 'HPLC');
    await typeInto('Preparation (optional)', '1:10');
    await typeInto('Dilution factor (optional)', '10');
    await typeInto('Deviation note (optional)', 'late draw');
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(assayPosted(api)).toEqual([
      SAMPLE_ID,
      {
        measurement_type_code: 'glucose',
        unit_symbol: 'g/L',
        value_numeric: 4.2,
        quality: 'good',
        method: 'HPLC',
        preparation: '1:10',
        dilution_factor: 10,
        note: 'late draw',
      },
    ]);
    expect(screen.getByLabelText('Value')).toHaveValue(null);
    expect(screen.getByLabelText('Sample code')).toHaveValue('S-001');
  });

  it('surfaces API failures and does not report success', async () => {
    api.on(
      'post',
      SAMPLE_RESULTS,
      refusal(409, { code: 'sample_code_exists', message: 'backend boom' })
    );
    const onCreated = await renderForm();

    await fillRequiredFields();
    await save();

    expect(await screen.findByText('backend boom')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save assay result' })).toBeEnabled()
    );
  });
});
