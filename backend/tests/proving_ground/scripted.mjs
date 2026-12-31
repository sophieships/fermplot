import { basename } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const button = (page, name) => page.getByRole('button', { name, exact: true });

async function metric(page, label, name) {
  await button(page, 'Metric for ' + label).click();
  await page.getByRole('combobox', { name: 'Search metrics' }).fill(name);
  await page
    .getByRole('option', { name: new RegExp('^' + name, 'i') })
    .first()
    .click();
}

async function ingest(page) {
  const outcome = page
    .getByRole('status')
    .filter({ hasText: 'Ingestion complete' })
    .or(page.getByRole('alert'));
  await outcome.first().waitFor({ timeout: 45_000 });
  const text = await outcome.first().innerText();
  return text.startsWith('Ingestion complete') ? 'Ingestion complete' : text;
}

async function collect(readings, vessel, job, answers) {
  for (const row of await readings.locator('tbody tr').all()) {
    const label = (await row.locator('td').first().innerText())
      .split('\n')[0]
      .split(' / ')
      .pop()
      .replace(/ \([^)]+\)$/, '');
    const requested = label === 'Product Concentration' && /protein concentration/i.test(job);
    if (!requested && !job.toLowerCase().includes(label.toLowerCase())) continue;
    const last = await row.locator('td').last().locator('span').first().innerText();
    const [number, unit] = last.split(' ');
    if (unit && Number.isFinite(Number(number))) {
      answers.push({ vessel, metric: label, value: Number(number), unit });
    }
  }
}

async function review(page, questions, answers, job, capture) {
  await page.getByLabel('Read file as').selectOption('layout');
  await button(page, 'Review layout').click();
  const review = page.getByRole('region', { name: 'Review the layout' });
  const alert = page.getByRole('alert');
  await review.or(alert).first().waitFor();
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
  const vessels = review.getByRole('radio', { name: /Vessel = V\d+/ });
  if (await vessels.count()) await vessels.first().check();
  const readings = review.locator('[aria-label="Readings"][aria-busy="false"]');
  await readings.or(alert).first().waitFor();
  const unmatched = alert.filter({ hasText: 'No uploaded columns matched the metric catalog' });
  if ((await unmatched.isVisible()) && (await review.getByText(/Two header rows/).count())) {
    await capture(await unmatched.innerText());
    const header = review.getByRole('spinbutton', { name: 'Header row' });
    await header.fill(String(Number(await header.inputValue()) + 1));
    await button(page, 'Apply').click();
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
    let retryAfter;
    page.on('response', (response) => {
      if (response.status() === 429 && response.url().endsWith('/preview')) {
        retryAfter = Number(response.headers()['retry-after']);
      }
    });
    for (const radio of await vessels.all()) {
      const vessel = (await radio.locator('..').innerText()).match(/Vessel = (V\d+)/)[1];
      if (!(await radio.isChecked())) {
        await Promise.all([
          page.waitForResponse((response) => response.url().endsWith('/preview')),
          radio.check(),
        ]);
        const retry = button(page, 'Retry');
        await readings.or(retry).first().waitFor();
        if (await retry.isVisible()) {
          if (!retryAfter) return review.innerText();
          await capture(vessel + ' — Too many requests. Try again shortly.');
          await delay(retryAfter * 1000);
          retryAfter = undefined;
          await retry.click();
          await readings.waitFor();
        }
      }
      await collect(readings, vessel, job, answers);
    }
    await capture('Reviewed the final vessel');
    await split.click();
    await button(page, 'New run for each empty row').click();
    await page.getByRole('button', { name: /^Split into \d+ runs$/ }).click();
    const outcomes = page.getByRole('table', { name: 'Series outcomes' });
    await outcomes.waitFor();
    await page.getByText(/series still ingesting/).waitFor({ state: 'hidden', timeout: 120_000 });
    return (await outcomes.innerText()).includes('Failed') ? 'Failed series' : 'Split complete';
  }
  await collect(readings, 'V01', job, answers);
  const approve = button(page, 'Approve');
  if (!(await approve.isEnabled())) return page.locator('#layout-review-reason').innerText();
  await capture('Reviewed ' + (await review.getByLabel('Profile name').inputValue()));
  await approve.click();
  return ingest(page);
}

export default async function drive({ files, job }, page, capture) {
  page.setDefaultTimeout(12_000);
  const answers = [],
    questions = [],
    stops = [];
  for (const path of files) {
    const file = basename(path);
    if (/notes\.txt$/i.test(file)) continue;
    await page.goto('/upload');
    await page.locator('#file-browse-input').setInputFiles(path);
    await page.getByLabel('Data timezone').selectOption('UTC');
    let message;
    try {
      if (/bio ht/i.test(file)) {
        await page.getByLabel('Read file as').selectOption('cedex_bio_ht');
        for (const [key, name] of [
          ['GLC3B', 'Glucose concentration'],
          ['LAC2B', 'Lactate concentration'],
        ]) {
          questions.push('Metric for ' + key);
          await metric(page, key, name);
        }
        await button(page, 'Upload').click();
        message = await ingest(page);
      } else {
        message = await review(page, questions, answers, job, capture);
      }
    } catch (error) {
      if (error.name !== 'TimeoutError') throw error;
      message = 'Script timeout: ' + error.message.split('\n')[0];
    }
    await capture(file + ' — ' + message);
    if (!['Ingestion complete', 'Split complete'].includes(message))
      stops.push(file + ' — ' + message);
  }
  return { answers, questions, left_out: [], stuck: stops.join('\n') || null };
}
