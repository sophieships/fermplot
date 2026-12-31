import { spawn } from 'node:child_process';
import { basename, dirname } from 'node:path';
import { createInterface } from 'node:readline';

export default async function drive(brief, page, capture) {
  const cwd = dirname(brief.files[0]);
  const files = brief.files.map((file) => basename(file));
  const agent = spawn(process.env.LAB_AGENT, [], {
    cwd,
    env: { PATH: process.env.PATH, HOME: cwd },
    stdio: ['pipe', 'pipe', 'inherit'],
  });
  const replies = createInterface({ input: agent.stdout })[Symbol.asyncIterator]();
  const failure = new Promise((_, reject) => agent.once('error', reject));
  page.once('close', () => agent.kill());
  try {
    agent.stdin.write(JSON.stringify({ ...brief, files }) + '\n');
    for (;;) {
      const png = await page.screenshot();
      const text = await page.locator('body').innerText();
      agent.stdin.write(
        JSON.stringify({ url: page.url(), text, png: png.toString('base64') }) + '\n'
      );
      const { value, done } = await Promise.race([replies.next(), failure]);
      if (done) throw new Error('Agent exited without a result');
      const step = JSON.parse(value);
      switch (step.action) {
        case 'click':
          await page.mouse.click(step.x, step.y);
          break;
        case 'type':
          await page.keyboard.insertText(step.text);
          break;
        case 'press':
          await page.keyboard.press(step.key);
          break;
        case 'scroll':
          await page.mouse.wheel(0, step.dy);
          break;
        case 'upload': {
          const i = files.indexOf(step.file);
          if (i < 0) throw new Error('File is outside this lab');
          await page.locator('input[type=file]').setInputFiles(brief.files[i]);
          break;
        }
        case 'capture':
          await capture(step.step, step.time);
          break;
        case 'finish':
          return step.result;
        default:
          throw new Error('Unknown browser action');
      }
    }
  } finally {
    agent.kill();
  }
}
