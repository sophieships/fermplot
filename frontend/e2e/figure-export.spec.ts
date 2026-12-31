import { readFile } from 'node:fs/promises';
import { expect } from '@playwright/test';
import { strFromU8, unzipSync } from 'fflate';
import { test } from './workspace-fixtures';

test('prints labeled comparison lines in standalone and packaged SVGs', async ({ page, runs }) => {
  const [first, second] = runs.comparison;
  await page.goto(
    `/analytics/compare?runs=${first.id},${second.id}&metrics=temperature&align=elapsed`
  );
  for (const packed of [false, true]) {
    await page.getByRole('button', { name: 'Temperature panel menu' }).click();
    if (!packed) await page.getByRole('menuitemradio', { name: /One column/ }).click();
    const download = page.waitForEvent('download');
    await page
      .getByRole('menuitem', { name: packed ? 'Images and data (ZIP)' : 'Export SVG' })
      .click();
    const bytes = await readFile(await (await download).path());
    const svg = packed
      ? Object.entries(unzipSync(bytes)).find(([name]) => name.endsWith('.svg'))![1]
      : bytes;
    const figure = await page.evaluate((source) => {
      const xml = new DOMParser().parseFromString(source, 'image/svg+xml');
      if (xml.querySelector('parsererror')) throw new Error(xml.documentElement.textContent!);
      const root = xml.querySelector('svg')!;
      const text = Array.from(xml.querySelectorAll('text'));
      const scale =
        (Number.parseFloat(root.getAttribute('width')!) * 72) / 25.4 / root.viewBox.baseVal.width;
      return {
        labels: text.map((node) => node.textContent),
        fonts: text.map((node) => node.style.fontFamily),
        points: Math.min(...text.map((node) => Number.parseFloat(node.style.fontSize))) * scale,
      };
    }, strFromU8(svg));
    expect(figure.fonts).toContainEqual(expect.stringContaining('JetBrains Mono'));
    expect(figure.points).toBeGreaterThanOrEqual(6);
    expect(figure.labels).toEqual(
      expect.arrayContaining(['Elapsed hours', '°C', '0', '[1]', '[2]'])
    );
    const legend = figure.labels.join('');
    expect(legend).toContain(`[1] ${first.name}`);
    expect(legend).toContain(`[2] ${second.name}`);
  }
});
