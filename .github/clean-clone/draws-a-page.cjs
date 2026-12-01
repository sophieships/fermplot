const { chromium } = require('playwright-core');

const origin = 'http://localhost:3000';
const persona = 'company-scientist';
const companyHistory = '00000000-0000-0000-0000-000000000101';
const demoRuns = 12;
const wait = { timeout: 120_000 };

async function demoRun() {
  const response = await fetch(`${origin}/api/runs`, {
    headers: { 'X-Dev-Persona': persona, 'X-Workspace-ID': companyHistory },
  });
  if (!response.ok) throw new Error(`GET /api/runs answered ${response.status}`);
  const { runs, total } = await response.json();
  if (total < demoRuns) {
    throw new Error(`Fictional Company History lists ${total} runs, not the ${demoRuns} demo runs`);
  }
  return { run: runs[0], total };
}

async function main() {
  const { run, total } = await demoRun();
  const browser = await chromium.launch();
  const context = await browser.newContext();
  await context.addCookies([{ name: 'fermplot_dev_persona', value: persona, url: origin }]);
  const page = await context.newPage();
  try {
    await page.goto(`${origin}/runs`);
    const link = page.getByRole('link', { name: run.name, exact: true });
    await link.waitFor(wait);
    await link.click();
    await page.getByRole('heading', { level: 1, name: run.name, exact: true }).waitFor(wait);
    console.log(`Drew ${page.url()}: ${run.name}, one of ${total} demo runs`);
  } catch (error) {
    console.error(`At ${page.url()} the page reads:\n${await page.locator('body').innerText()}`);
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
