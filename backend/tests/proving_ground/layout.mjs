function only(options) {
  if (options.length === 1) return options[0];
}

function choose(question, options, evidence, { vessel, labels, story }) {
  const match = (pattern) => only(options.filter((text) => pattern.test(text)));
  if (question === 'Sheet') {
    const sheets = options.filter((name) => !/unlikely|mostly text|empty|unreadable/i.test(name));
    return only(sheets) ?? only(sheets.filter((name) => story.includes(name)));
  }
  if (question === 'Table') {
    const timed = options.filter((text) => /\bTimes\b/.test(text));
    if (timed.length === 1) return timed[0];
    // A title above the field names can also be proposed as a second header.
    const headers = timed.filter((text) => !text.includes('Two header rows'));
    if (new Set(timed.map((text) => text.replace(/[A-Z]+\d+:([A-Z]+\d+).*/, '$1'))).size === 1)
      return only(headers);
  }
  if (question === 'Series') {
    const series = options.filter((name) => name.includes(' = '));
    const selected = series.filter((name) => labels.includes(name.split(' = ').at(-1)));
    if (vessel) {
      const own = only(selected.filter((name) => name.endsWith(' = ' + vessel)));
      if (own) return own;
      if (
        series.length &&
        series.every((name) =>
          /unit|sample|analyte|compound|tag|metric|channel|status|validation|quality|échantillon|composé/i.test(
            name.split(' = ')[0]
          )
        )
      )
        return match(/^No column names the series$/);
    }
    // One selection opens the preview and its split control for all named vessels.
    if (!vessel && selected.length === series.length && selected.length > 1) return selected[0];
  }
  if (question.startsWith('Constant column:')) {
    if (/\b(status|batch|phase|quality|state|flag|unit)\b|unité/i.test(question + ' ' + evidence))
      return match(/^Unread$/) ?? match(/^Identifier$/);
    if (/\b(id|identifier|vessel|reactor|tank|cuve|lot|plate)\b/i.test(question))
      return match(/^Identifier$/);
    if (/\b(setpoint|sp|pv)\b/i.test(question)) return match(/^Value$/);
  }
  if (question.startsWith('Time column')) {
    return (
      match(/timestamp|date.?time|\bclock\b|\butc\b/i) ?? match(/^(?:time|elapsed|process time)\b/i)
    );
  }
  if (question.startsWith('Date order')) {
    if (/day.first|day.month.year|dd.mm.yyyy/i.test(story)) return match(/^Day first/i);
    if (/month.first|month.day.year|mm.dd.yyyy/i.test(story)) return match(/^Month first/i);
  }
  if (question.startsWith('Elapsed time unit')) {
    const unit = only(
      ['hours', 'minutes', 'seconds', 'days'].filter((name) =>
        story.toLowerCase().includes('in ' + name)
      )
    );
    if (unit) return match(new RegExp('^' + unit, 'i'));
  }
}

export async function resolveLayout(page, context, ask) {
  for (;;) {
    const tableLegend = page.locator('legend').filter({ hasText: /^Table$/ });
    // A custom header row need not be one of the suggested tables.
    const choosingTable = await page
      .getByText('Choose the table to read.', { exact: true })
      .isVisible();
    const fields = page.locator('fieldset:visible');
    const group = (choosingTable ? fields : fields.filter({ hasNot: tableLegend }))
      .filter({
        has: page.getByRole('radio'),
        hasNot: page.getByRole('radio', { checked: true }),
      })
      .first();
    if (!(await group.count())) return;
    const question = await group.locator('legend').innerText();
    const choices = group
      .locator('label')
      .filter({ has: page.getByRole('radio', { disabled: false }) });
    const options = (await choices.allInnerTexts()).map((text) => text.trim().replace(/\s+/g, ' '));
    const response = choose(
      question,
      options,
      (await group.locator('p').allInnerTexts()).join(' '),
      context
    );
    ask(question, response);
    if (!response) return 'Unresolved question: ' + question;
    await choices.nth(options.indexOf(response)).getByRole('radio').click();
    await page
      .locator('div[aria-busy="true"]')
      .filter({ has: page.getByRole('group') })
      .waitFor({ state: 'hidden' });
  }
}
