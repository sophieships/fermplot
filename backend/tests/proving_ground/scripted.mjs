import { basename } from 'node:path';
import { readFile } from 'node:fs/promises';

const button = (page, name) => page.getByRole('button', { name, exact: true });

async function metric(page, label, name) {
  await button(page, 'Metric for ' + label).click();
  await page.getByRole('combobox', { name: 'Search metrics' }).fill(name);
  await page
    .getByRole('option', { name: new RegExp('^' + name, 'i') })
    .first()
    .click();
}

async function ingest(page, runs, vessel) {
  const outcome = page
    .getByRole('status')
    .filter({ hasText: 'Ingestion complete' })
    .or(page.getByRole('alert'))
    .first();
  await outcome.waitFor({ timeout: 45_000 });
  if (!(await outcome.innerText()).startsWith('Ingestion complete')) return outcome.innerText();
  runs.set(await outcome.getByRole('link', { name: 'View run' }).getAttribute('href'), vessel);
  return 'Ingestion complete';
}

async function readRun(page, href, vessel, requested, answers, capture) {
  const targets = requested.filter((r) => r.vessel === vessel);
  if (!targets.length) return;
  const url = new URL(href, page.url());
  url.searchParams.set('tab', 'data');
  url.searchParams.set('metrics', targets.map((r) => r.code).join(','));
  await page.goto(url.href);
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  const plots = page.getByRole('button', { name: / panel menu$/ });
  await plots
    .or(page.getByTestId('run-data-empty-state'))
    .or(page.getByTestId('no-metrics-empty-state'))
    .or(page.getByRole('alert'))
    .first()
    .waitFor();
  let found = false;
  for (const { metric, label, time } of targets) {
    const menu = button(page, label + ' panel menu');
    if (!(await menu.isVisible())) continue;
    await menu.click();
    await page.getByRole('menuitem', { name: 'View as table' }).click();
    const sheet = page.getByTestId('metric-table-sheet');
    await sheet.locator('tbody tr').last().scrollIntoViewIfNeeded();
    const reading = await capture(vessel + ' · ' + label, time);
    if (reading?.value != null) {
      found = true;
      answers.push({ vessel, metric, time, unit: reading.unit, value: reading.value });
    }
    await page.keyboard.press('Escape');
    await sheet.waitFor({ state: 'hidden' });
  }
  if (!found) await capture(vessel + ' · Requested measurements unavailable');
}

async function review(page, questions, runs, friction, capture, vessel) {
  await page.getByLabel('Read file as').selectOption('layout');
  await button(page, 'Review layout').click();
  const review = page.getByRole('region', { name: 'Review the layout' });
  const alert = page.getByRole('alert');
  const match = page.getByRole('region', { name: /^(Matching|Partly matching|Review) profiles?$/ });
  await review.or(alert).or(match).first().waitFor();
  if (await match.isVisible()) {
    await capture('Previously approved layout');
    if (await match.getByRole('heading', {name: 'Matching profile', exact:true}).count()) {
      await button(match,'Upload').click();
      return ingest(page,runs,vessel);
    }
    questions.push(await match.getByRole('heading').innerText());
    return match.innerText();
  }
  if (!(await review.isVisible())) return alert.first().innerText();
  const table = review.getByRole('group', { name: 'Table', exact: true });
  if ((await table.isVisible()) && !(await table.getByRole('radio', { checked: true }).count())) {
    questions.push('Table');
    await table.getByRole('radio').first().check();
    await review.getByText('Reading the chosen table…').waitFor({ state: 'hidden' });
  }
  for (const group of await review.locator('fieldset').all()) {
    if (!(await group.getByRole('radio', { checked: true }).count())) {
      questions.push(await group.locator('legend').innerText());
    }
  }
  const noClock = review.getByText(/No column holds times/);
  if (await noClock.isVisible()) return noClock.innerText();
  const vessels = review.getByRole('radio', { name: /\bVessel = / });
  if (await vessels.count()) await vessels.first().check();
  const readings = review.locator('[aria-label="Readings"][aria-busy="false"]');
  const decision = review.locator('#layout-review-reason').filter({
    hasText: /Answer every question|Choose the table|No layout reads|Unknown layout question/,
  });
  await readings.or(alert).or(decision).first().waitFor();
  if (await decision.isVisible()) return decision.innerText();
  const unmatched = alert.filter({ hasText: 'No uploaded columns matched the metric catalog' });
  if ((await unmatched.isVisible()) && (await review.getByText(/Two header rows/).count())) {
    await capture(await unmatched.innerText());
    const header = review.getByRole('spinbutton', { name: 'Header row' });
    await header.fill(String(Number(await header.inputValue()) + 1));
    await button(page, 'Apply').click();
    friction.push('Moved the header to row ' + (await header.inputValue()));
    await review.getByRole('cell', { name: 'Preamble', exact: true }).waitFor();
    if (await vessels.count()) {
      questions.push('Series');
      await vessels.first().check();
    }
    await readings.waitFor();
    await review.getByText('Reading the file under these answers…').waitFor({ state: 'hidden' });
  }
  if (await alert.count()) return alert.first().innerText();
  const split = button(page, 'Split into runs');
  if (await split.isVisible()) {
    await split.click();
    await button(page, 'New run for each empty row').click();
    await page.getByRole('button', { name: /^Split into \d+ runs$/ }).click();
    const outcomes = page.getByRole('table', { name: 'Series outcomes' });
    await outcomes.or(alert).first().waitFor();
    if (!(await outcomes.isVisible())) return alert.first().innerText();
    await page.getByText(/series still ingesting/).waitFor({ state: 'hidden', timeout: 120_000 });
    for (const row of await outcomes.locator('tbody tr').all()) {
      if (await row.getByText('Completed', { exact: true }).count()) {
        runs.set(
          await row.getByRole('link').getAttribute('href'),
          await row.locator('td').first().innerText()
        );
      }
    }
    return (await outcomes.innerText()).includes('Failed') ? 'Failed series' : 'Split complete';
  }
  const approve = button(page, 'Approve');
  if (!(await approve.isEnabled())) return page.locator('#layout-review-reason').innerText();
  await capture('Reviewed ' + (await review.getByLabel('Profile name').inputValue()));
  await approve.click();
  return ingest(page, runs, vessel);
}

export default async function drive({ files, requested, analytes, vessels }, page, capture) {
  page.setDefaultTimeout(15_000);
  const runs = new Map(),
    answers = [],
    questions = [],
    stops = [],
    friction = [];
  for (const path of files) {
    const file = basename(path);
    const vessel = vessels[file] ?? requested[0]?.vessel;
    const text = file.endsWith('.txt') ? await readFile(path, 'utf8') : null;
    const analyzer = text?.includes('#ARC-FILE#');
    if (text !== null && !analyzer && !/[\t;,]/.test(text)) continue;
    await page.goto('/upload');
    await page.locator('#file-browse-input').setInputFiles(path);
    await page.getByLabel('Data timezone').selectOption('UTC');
    let message;
    if (analyzer) {
      await page.getByLabel('Read file as').selectOption('cedex_bio_ht');
      for (const [test, label] of Object.entries(analytes)) {
        questions.push('Metric for ' + test);
        await metric(page, test, label);
      }
      if (runs.size === 1) {
        const [href] = runs.keys();
        const run = new URL(href, page.url()).pathname.split('/').pop();
        await page.getByLabel('Add to run').selectOption(run);
      }
      await button(page, 'Upload').click();
      message = await ingest(page, runs, vessel);
    } else {
      message = await review(page, questions, runs, friction, capture, vessel);
    }
    await capture(file + ' — ' + message);
    if (!['Ingestion complete', 'Split complete'].includes(message))
      stops.push(file + ' — ' + message);
  }
  for (const [href, vessel] of runs) await readRun(page, href, vessel, requested, answers, capture);
  return { answers, questions, friction, stuck: stops.join('\n') || null };
}
