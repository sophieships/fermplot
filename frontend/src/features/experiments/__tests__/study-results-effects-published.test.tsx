import { readFileSync } from 'node:fs';
import path from 'node:path';
import { screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { openStudyResults, serveStudyResults } from './study-results-harness';

interface PublishedExample {
  design: { factors: string[]; cells: { levels: string[]; readings: number[] }[] };
  published: {
    terms: { factors: string[]; df: number; f_statistic: string; p_value: string }[];
    residual: { sum_of_squares: string; df: number; standard_deviation: string };
    cell_means: { levels: string[]; mean: string }[];
  };
}

const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(path.resolve(__dirname, '../../../../../docs/contracts', name), 'utf8'));
// CI finds this test by the text `fixtures/golden/<name>` when only the golden file changes.
const effects = fixture('fixtures/golden/study-effects.json') as StudyEffectsRead;
const { design, published } = fixture('fixtures/battery-life-experiment.json') as PublishedExample;

const PAGE_FIGURES = 4;
const asPage = (value: string) => String(Number(Number(value).toPrecision(PAGE_FIGURES)));

/** Checks that `text` has the page's rounding and equals `book` to the figures both print. */
function expectPrinted(text: string, book: string) {
  const figures = Math.min(PAGE_FIGURES, book.replace('.', '').replace(/^0+/, '').length);
  expect(text).toBe(asPage(text));
  expect(Number(text).toPrecision(figures)).toBe(Number(book).toPrecision(figures));
}

/** Reads each body row of a table as its text under each heading that a reader can see. */
function readTable(table: HTMLElement) {
  const headings = within(table)
    .getAllByRole('columnheader')
    .map((heading) => heading.textContent);
  const [, ...rows] = within(table)
    .getAllByRole<HTMLTableRowElement>('row')
    .map((row) => [...row.cells].map((cell) => cell.textContent));
  return rows.map((row) => Object.fromEntries(headings.map((name, index) => [name, row[index]])));
}

it('shows the published results of the battery life experiment', async () => {
  const [response] = effects.responses;
  serveStudyResults().on('get', '/api/experiments/{experiment_id}/effects', effects);
  await openStudyResults('Effects', 'viewer');
  const region = await screen.findByRole('region', { name: `Effects of ${response.label}` });
  const panel = within(region);

  const terms = readTable(panel.getByRole('region', { name: `Terms for ${response.label}` }));
  expect(terms).toHaveLength(published.terms.length);
  for (const [index, term] of published.terms.entries()) {
    expect(terms[index]).toMatchObject({
      Term: term.factors.join(' × '),
      df: `${term.df}, ${published.residual.df}`,
      p: term.p_value.replace('<', '< '),
      Detection: 'Detected',
    });
    expectPrinted(terms[index]['F (Type II)'], term.f_statistic);
  }

  const cells = readTable(panel.getByRole('table', { name: 'Cell means' }));
  expect(cells).toHaveLength(published.cell_means.length);
  for (const [index, { levels, mean }] of published.cell_means.entries()) {
    expect(design.factors.map((factor) => cells[index][factor])).toEqual(levels);
    expect(cells[index].Units).toBe(String(design.cells[index].readings.length));
    const [value, unit] = cells[index].Mean.split(' ');
    expectPrinted(value, mean);
    expect(unit).toBe(response.output_unit?.symbol);
  }

  const { residual } = published;
  const runs = design.cells.flatMap((cell) => cell.readings).length;
  expect(panel.getByText('Pure error').parentElement).toHaveTextContent(
    `SS ${asPage(residual.sum_of_squares)} · ${residual.df} df`
  );
  expect(region).toHaveTextContent(
    `Residual standard deviation ${residual.standard_deviation} on ${residual.df} df · ${runs} independent values from ${runs} runs used`
  );
});
