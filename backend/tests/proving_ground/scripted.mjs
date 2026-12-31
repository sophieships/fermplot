import { basename } from 'node:path';
import { readFile } from 'node:fs/promises';
import { resolveLayout } from './layout.mjs';

const button = (page, name) => page.getByRole('button', { name, exact: true });

async function metric(page, label, name) {
  await button(page, 'Metric for ' + label).click();
  await page.getByRole('combobox', { name: 'Search metrics' }).fill(name);
  await page
    .getByRole('option')
    .filter({ has: page.getByText(name, { exact: true }) })
    .click();
}

async function ingest(page, runs, vessel) {
  const outcome = page
    .getByRole('status')
    .filter({ has: page.getByRole('link', { name: 'View run' }) })
    .or(page.getByRole('alert'))
    .first();
  await outcome.waitFor({ timeout: 45_000 });
  if ((await outcome.getAttribute('role')) === 'alert') return outcome.innerText();
  runs.set(vessel, await outcome.getByRole('link', { name: 'View run' }).getAttribute('href'));
  return 'Ingestion complete';
}

function calculate(method, readings) {
  const initial = readings[0];
  const final = readings[1];
  const values = readings.map((reading) => Number(reading.value));
  const change = values[1] - values[0];
  switch (method) {
    case 'peak':
      return Math.max(...values);
    case 'mean':
      return values.reduce((total, value) => total + value, 0) / values.length;
    case 'productivity':
      return change / (final.time - initial.time);
    case 'log_slope':
      return Math.log(values[1] / values[0]) / (final.time - initial.time);
    case 'yield':
      return change / (values[2] - values[3]);
  }
}

async function readRun(page, href, vessel, requested, answers, capture, exportPanel) {
  const jobs = requested.filter((r) => r.vessel === vessel);
  const inputs = new Set(jobs.flatMap((job) => job.inputs ?? []));
  const targets = jobs.flatMap((job) => job.inputs ?? [job]).filter((r) => r.vessel === vessel);
  if (!targets.length) return;
  const url = new URL(href, page.url());
  url.searchParams.set('tab', 'data');
  url.searchParams.set('metrics', [...new Set(targets.map((r) => r.code))].join(','));
  await page.goto(url.href);
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  const plots = page.getByRole('button', { name: / panel menu$/ });
  await plots
    .or(page.getByTestId('run-data-empty-state'))
    .or(page.getByTestId('no-metrics-empty-state'))
    .or(page.getByRole('alert'))
    .first()
    .waitFor();
  const all = page.getByRole('checkbox', { name: /^Show all .* metrics$/ });
  if ((await all.isVisible()) && !(await all.isChecked())) {
    for (const r of targets) {
      if (!(await button(page, r.label + ' panel menu').isVisible())) {
        await all.click();
        await plots.first().waitFor();
        await page
          .getByText('Updating the visible window…', { exact: true })
          .waitFor({ state: 'hidden' });
        break;
      }
    }
  }
  const readings = new Map();
  for (const label of new Set(targets.map((r) => r.label))) {
    const input = targets.find((target) => target.label === label);
    const menu = button(page, label + ' panel menu').or(
      button(page, input.metric + ' · As reported panel menu')
    );
    if (!(await menu.isVisible())) continue;
    await menu.click();
    const requests = targets.filter((r) => r.label === label);
    // The table rounds to four significant figures. Use the chart's CSV for arithmetic.
    const points = requests.some((r) => inputs.has(r)) ? await exportPanel() : null;
    if (points) await menu.click();
    await page.getByRole('menuitem', { name: 'View as table' }).click();
    const sheet = page.getByTestId('metric-table-sheet');
    await sheet.locator('tbody tr').last().scrollIntoViewIfNeeded();
    for (const target of requests) {
      const reading = await capture(vessel + ' · ' + label, target.time);
      if (reading?.value == null) continue;
      if (!inputs.has(target)) readings.set(target, reading);
      else {
        const values = new Set(
          points.filter(([x]) => Math.abs(x - target.time) < 1e-9).map(([, y]) => y)
        );
        if (values.size === 1) readings.set(target, { unit: reading.unit, value: [...values][0] });
      }
    }
    await page.keyboard.press('Escape');
    await sheet.waitFor({ state: 'hidden' });
  }
  for (const job of jobs) {
    const { metric, time, unit, calculation, inputs } = job;
    if (calculation) {
      if (!inputs?.length || !inputs.every((r) => readings.get(r)?.unit === r.unit)) continue;
      const value = calculate(
        job.method,
        inputs.map((r) => ({ time: r.time, value: readings.get(r).value }))
      );
      if (Number.isFinite(value)) answers.push({ vessel, metric, time, unit, value });
    } else if (readings.has(job)) {
      const reading = readings.get(job);
      answers.push({ vessel, metric, time, unit: reading.unit, value: reading.value });
    }
  }
  if (
    jobs.some(
      (r) => !answers.some((a) => a.vessel === vessel && a.metric === r.metric && a.time === r.time)
    )
  )
    await capture(vessel + ' · Requested measurements unavailable');
}

function runId(href, page) {
  return new URL(href, page.url()).pathname.split('/').pop();
}

async function chooseRun(page, href) {
  const dialog = page.getByRole('dialog');
  const row = dialog.getByRole('listitem').filter({ hasText: runId(href, page).slice(0, 8) });
  const choices = dialog.getByRole('listitem');
  await choices.first().waitFor();
  while (!(await row.count())) {
    const next = button(dialog, 'Next');
    if (!(await next.isVisible()) || !(await next.isEnabled())) return false;
    const first = await choices.first().innerText();
    await next.click();
    await choices.filter({ hasText: first }).waitFor({ state: 'hidden' });
  }
  await row.getByRole('radio').check();
  await button(dialog, 'Use this run').click();
  await dialog.waitFor({ state: 'hidden' });
  return true;
}

async function splitRuns(page, runs, labels) {
  await button(page, 'Split into runs').click();
  const alert = page.getByRole('alert').first();
  const series = page.getByRole('table', { name: 'Series', exact: true });
  await series.or(alert).first().waitFor();
  if (!(await series.isVisible())) return alert.innerText();
  for (const row of await series.locator('tbody tr').all()) {
    const vessel = await row.locator('td').first().innerText();
    if (!labels.includes(vessel)) return 'Unknown vessel: ' + vessel;
    if (!runs.has(vessel)) continue;
    await row.getByLabel('Destination of ' + vessel).selectOption('run');
    if (!(await chooseRun(page, runs.get(vessel)))) return 'Run not offered: ' + vessel;
  }
  if (
    await series
      .locator('select')
      .evaluateAll((fields) => fields.some((field) => field.value === 'none'))
  )
    await button(page, 'New run for each empty row').click();
  await page.getByRole('button', { name: /^Split into \d+ runs?$/ }).click();
  const outcomes = page.getByRole('table', { name: 'Series outcomes' });
  await outcomes.or(alert).first().waitFor();
  if (!(await outcomes.isVisible())) {
    const problem = series.locator('[id]').filter({ hasText: /\S/ }).first();
    return (await problem.isVisible()) ? problem.innerText() : alert.innerText();
  }
  await page.getByText(/series still ingesting/).waitFor({ state: 'hidden', timeout: 120_000 });
  for (const row of await outcomes.locator('tbody tr').all()) {
    if (await row.getByText(/^(Completed|[\d,]+ readings? left out)$/).count()) {
      runs.set(
        await row.locator('td').first().innerText(),
        await row.getByRole('link').getAttribute('href')
      );
    }
  }
  return (await outcomes.innerText()).includes('Failed') ? 'Failed series' : 'Split complete';
}

async function review(page, context, capture) {
  const { runs, vessel, labels, ask, growing } = context;
  await button(page, 'Review layout').click();
  const review = page.getByRole('region', { name: 'Review the layout' });
  const alert = page.getByRole('alert').first();
  const match = page.getByRole('region', { name: /^(Matching|Partly matching|Review) profiles?$/ });
  const manual = button(page, 'Review columns manually');
  await review
    .or(alert)
    .or(match)
    .or(manual)
    .or(page.getByRole('group', { name: 'Sheet' }))
    .first()
    .waitFor();
  if (await manual.isVisible()) {
    ask('Built-in layout', 'Review columns manually');
    await manual.click();
  }
  const reason = page.locator('#layout-review-reason');
  const settle = async () => {
    await page
      .locator('[aria-busy="true"]')
      .filter({ has: page.getByLabel('Header row') })
      .waitFor({ state: 'hidden' });
    await reason
      .filter({ hasText: /Reading the (file|chosen table)/ })
      .waitFor({ state: 'hidden' });
  };
  if (growing) {
    await settle();
    return 'No replacement offered for growing export: ' + growing;
  }
  if (await match.isVisible()) {
    await capture('Previously approved layout');
    const question = await match.getByRole('heading').first().innerText();
    if (question === 'Matching profile' && vessel) {
      await settle();
      if (await reason.isVisible()) return reason.innerText();
      await button(match, 'Upload').click();
      return ingest(page, runs, vessel);
    }
    ask(question, 'New profile');
    await button(match, 'New profile').click();
  }
  if ((await alert.isVisible()) && !(await review.isVisible())) return alert.innerText();
  const unresolved = await resolveLayout(page, context, ask);
  if (unresolved) return unresolved;
  await settle();
  if (await alert.filter({ hasText: /No metrics matched/ }).isVisible()) {
    const heads = await review
      .getByRole('row')
      .filter({ has: page.getByText('Header', { exact: true }) })
      .locator('td')
      .allInnerTexts();
    if (heads.length && heads.every((name) => name.startsWith(heads[0].split(' / ')[0] + ' / '))) {
      const header = review.getByRole('spinbutton', { name: 'Header row' });
      await capture(await alert.innerText());
      const row = Number(await header.inputValue()) + 1;
      await header.fill(String(row));
      await button(page, 'Apply').click();
      context.friction.push('Moved the header to row ' + row);
      await review
        .getByRole('cell')
        .filter({ hasText: heads[0].split(' / ')[0] + ' / ' })
        .first()
        .waitFor({ state: 'hidden' });
      await settle();
      const stop = await resolveLayout(page, context, ask);
      if (stop) return stop;
      await settle();
    }
    const missing = review
      .getByRole('button', { name: /^Metric for / })
      .filter({ hasText: 'Assign metric' });
    for (const label of await missing.evaluateAll((items) =>
      items.map((item) => item.getAttribute('aria-label').slice('Metric for '.length))
    )) {
      const field = label.split(' / ').at(-1);
      const unit = field.match(/ (?:\((.+)\)|\[(.+)\])$/);
      const name = unit ? field.slice(0, unit.index) : field;
      const target = context.channels[name];
      if (!target || !(unit || /^ph(\.pv)?$/i.test(name))) continue;
      ask('Metric for ' + label, target);
      await metric(page, label, target);
      const symbol = unit ? (unit[1] ?? unit[2]) : 'pH';
      await review.getByLabel('Unit for ' + label, { exact: true }).click();
      const options = page.getByRole('option');
      await options.first().waitFor();
      const choices = await options.allInnerTexts();
      const index = choices.findIndex((text) => text.split(' (')[0].replace(/^°/, '') === symbol);
      ask('Unit for ' + label, choices[index]);
      if (index < 0) return 'Unresolved question: Unit for ' + label;
      await options.nth(index).click();
      await settle();
    }
  }
  if (await alert.isVisible()) return alert.innerText();
  if (await reason.isVisible()) {
    const message = await reason.innerText();
    if (message.startsWith('Choose a unit')) ask(message);
    return message;
  }
  if (!vessel) {
    if (await button(page, 'Split into runs').isVisible()) return splitRuns(page, runs, labels);
    ask('Which vessel?');
    return 'Unresolved question: Which vessel?';
  }
  await capture('Reviewed ' + (await review.getByLabel('Profile name').inputValue()));
  await button(page, 'Approve').click();
  return ingest(page, runs, vessel);
}

export default async function drive(
  { files, requested, analytes, vessels, story, channels },
  page,
  capture,
  state
) {
  const { runs, previous, attempt } = state;
  const { answers, questions, responses, friction } = attempt;
  const labels = [...new Set([...requested.map((item) => item.vessel), ...Object.values(vessels)])];
  const ask = (question, response) => {
    questions.push(question);
    responses.push(response ?? null);
  };
  for (const path of files) {
    const file = basename(path);
    const vessel = vessels[file] ?? (labels.length === 1 ? labels[0] : null);
    const data = await readFile(path);
    const analyzer = /\.txt$/i.test(file) && data.includes('#ARC-FILE#');
    if (/\.txt$/i.test(file) && !analyzer && !/[\t;,]/.test(data.toString())) continue;
    const earlier = previous.find(
      (entry) =>
        entry.vessel === vessel &&
        data.length > entry.data.length &&
        data.subarray(0, entry.data.length).equals(entry.data)
    );
    await page.goto('/upload');
    await page.locator('#file-browse-input').setInputFiles(path);
    await page.getByLabel('Read file as').selectOption(analyzer ? 'cedex_bio_ht' : 'layout');
    const zone = page.getByLabel('Data timezone');
    const zones = await zone
      .locator('option')
      .evaluateAll((options) => options.map((option) => option.value));
    const named =
      zones.find((name) => name && story.includes(name)) ??
      zones.find(
        (name) =>
          name.includes('/') && story.includes(name.split('/')[1].replaceAll('_', ' ') + ' time')
      );
    await zone.selectOption(named ?? 'UTC');
    let message;
    if (analyzer && !vessel) {
      ask('Which vessel?');
      message = 'Unresolved question: Which vessel?';
    } else if (analyzer) {
      for (const [test, label] of Object.entries(analytes)) {
        ask('Metric for ' + test, label);
        await metric(page, test, label);
      }
      if (runs.has(vessel)) {
        const add = page.getByLabel('Add to run');
        const id = runId(runs.get(vessel), page);
        if (await add.locator('option[value="' + id + '"]').count()) await add.selectOption(id);
        else message = 'Run not offered: ' + vessel;
      }
      if (earlier) message = 'No replacement offered for growing export: ' + earlier.file;
      if (!message) {
        await button(page, 'Upload').click();
        message = await ingest(page, runs, vessel);
      }
    } else {
      if (runs.has(vessel)) {
        const choose = button(page, 'Choose existing run');
        if (await choose.isVisible()) {
          await choose.click();
          if (!(await chooseRun(page, runs.get(vessel)))) message = 'Run not offered: ' + vessel;
        } else message = 'No existing run choice for ' + vessel;
      }
      message ??= await review(
        page,
        { runs, vessel, labels, story, channels, friction, ask, growing: earlier?.file },
        capture
      );
    }
    await capture(file + ' — ' + message);
    if (!['Ingestion complete', 'Split complete'].includes(message)) {
      attempt.stuck = file + ' — ' + message;
      return attempt;
    }
    previous.push({ vessel, file, data });
  }
  for (const [vessel, href] of runs)
    await readRun(page, href, vessel, requested, answers, capture, state.exportPanel);
  return attempt;
}
