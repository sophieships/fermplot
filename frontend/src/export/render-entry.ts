import { spawnSync } from 'node:child_process';
import { connect } from 'node:net';
import { lookup } from 'node:dns/promises';
import { existsSync, mkdirSync, readFileSync, readSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { PublicationManifestSchema } from './publication-manifest.schema';
import { PUBLICATION_PROFILE, renderPublicationHtml } from './publication-html';

/**
 * The render child of the export worker. It waits for `GO` on stdin so the coordinator
 * records its identity first, renders one manifest into one file, prints one JSON report
 * line and exits. It never opens a database or the network; the coordinator starts it in
 * an empty network namespace and the probe mode verifies that on the worker's host.
 */
const EXIT_BEFORE_GO = 3;
const EXIT_FAILED = 2;
const CHROMIUM = process.env.FERMPLOT_CHROMIUM ?? '/usr/bin/chromium';
const PRINT_TIMEOUT_MS = 110_000;

interface Args {
  manifest: string;
  format: 'html' | 'pdf';
  out: string;
  manifestHash: string;
  work: string;
  probe: boolean;
}

function parseArgs(argv: readonly string[]): Args {
  const values = new Map<string, string>();
  let probe = false;
  for (let index = 0; index < argv.length; index += 1) {
    const flag = argv[index];
    if (flag === '--probe') {
      probe = true;
      continue;
    }
    const value = argv[index + 1];
    if (!flag.startsWith('--') || value === undefined) throw new Error(`bad argument ${flag}`);
    values.set(flag.slice(2), value);
    index += 1;
  }
  const format = values.get('format') ?? 'html';
  if (format !== 'html' && format !== 'pdf') throw new Error(`unsupported format ${format}`);
  return {
    manifest: values.get('manifest') ?? '',
    format,
    out: values.get('out') ?? '',
    manifestHash: values.get('manifest-hash') ?? '',
    work: values.get('work') ?? process.cwd(),
    probe,
  };
}

function report(document: Record<string, unknown>): void {
  process.stdout.write(`${JSON.stringify(document)}\n`);
}

function readLine(): string {
  const chunk = Buffer.alloc(1);
  let line = '';
  for (;;) {
    let read = 0;
    try {
      read = readSync(0, chunk, 0, 1, null);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'EAGAIN') continue;
      throw error;
    }
    if (read === 0) return line;
    if (chunk[0] === 0x0a) return line;
    line += String.fromCharCode(chunk[0]);
  }
}

function chromiumVersion(): string {
  const result = spawnSync(CHROMIUM, ['--version'], { encoding: 'utf8', timeout: 20_000 });
  return result.stdout.trim() || `unknown (${result.stderr.trim()})`;
}

function chromiumFlags(work: string): string[] {
  return [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-sync',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-dev-shm-usage',
    '--hide-scrollbars',
    '--font-render-hinting=none',
    `--force-device-scale-factor=${PUBLICATION_PROFILE.deviceScaleFactor}`,
    `--lang=${PUBLICATION_PROFILE.locale}`,
    '--host-resolver-rules=MAP * ~NOTFOUND',
    `--user-data-dir=${path.join(work, 'profile')}`,
  ];
}

function chromiumEnvironment(work: string): NodeJS.ProcessEnv {
  return {
    NODE_ENV: 'production',
    PATH: process.env.PATH ?? '/usr/bin:/bin',
    HOME: work,
    TZ: PUBLICATION_PROFILE.timeZone,
    LANG: 'en_US.UTF-8',
    XDG_CONFIG_HOME: path.join(work, 'xdg'),
    XDG_CACHE_HOME: path.join(work, 'xdg'),
  };
}

function printPdf(htmlPath: string, out: string, work: string): void {
  const result = spawnSync(
    CHROMIUM,
    [
      ...chromiumFlags(work),
      '--no-pdf-header-footer',
      '--run-all-compositor-stages-before-draw',
      '--virtual-time-budget=5000',
      `--print-to-pdf=${out}`,
      `file://${htmlPath}`,
    ],
    { encoding: 'utf8', timeout: PRINT_TIMEOUT_MS, env: chromiumEnvironment(work) }
  );
  if (result.status !== 0 || !existsSync(out)) {
    throw Object.assign(new Error(`chromium print failed: ${result.stderr.slice(-800)}`), {
      code: 'browser_failed',
      signal: result.signal,
    });
  }
}

async function networkIsUnreachable(): Promise<boolean> {
  const connectRefused = await new Promise<boolean>((resolve) => {
    const socket = connect({ host: '127.0.0.1', port: 9 });
    socket.setTimeout(2000, () => {
      socket.destroy();
      resolve(false);
    });
    socket.on('connect', () => {
      socket.destroy();
      resolve(false);
    });
    socket.on('error', (error: NodeJS.ErrnoException) =>
      resolve(error.code === 'ENETUNREACH' || error.code === 'EACCES' || error.code === 'EPERM')
    );
  });
  const dnsFails = await lookup('example.invalid').then(
    () => false,
    () => true
  );
  return connectRefused && dnsFails;
}

interface SandboxStatus {
  started: boolean;
  zygote: boolean;
  seccompRenderers: number;
  adequate: boolean;
}

// Headless Chromium serves chrome://sandbox as the New Tab page, so the proof is the
// browser's own sandbox log: it exits non-zero without a usable layer-1 sandbox (no
// --no-sandbox is ever passed) and logs every renderer's seccomp-bpf activation.
function sandboxStatus(work: string): SandboxStatus {
  const result = spawnSync(
    CHROMIUM,
    [...chromiumFlags(work), '--enable-logging=stderr', '--v=1', '--dump-dom', 'about:blank'],
    { encoding: 'utf8', timeout: 60_000, env: chromiumEnvironment(work) }
  );
  const renderers =
    result.stderr.match(/Activated seccomp-bpf sandbox for process type: renderer/g) ?? [];
  const zygote = /ZygoteMain: initializing/.test(result.stderr);
  const started = result.status === 0;
  return {
    started,
    zygote,
    seccompRenderers: renderers.length,
    adequate: started && zygote && renderers.length > 0,
  };
}

async function probe(work: string): Promise<number> {
  mkdirSync(work, { recursive: true });
  const sandbox = sandboxStatus(work);
  const isolated = await networkIsUnreachable();
  report({
    outcome: 'probed',
    sandbox,
    network: isolated ? 'unreachable' : 'reachable',
    browser: chromiumVersion(),
    node: process.version,
  });
  return sandbox.adequate && isolated ? 0 : EXIT_FAILED;
}

async function render(args: Args): Promise<number> {
  if (readLine() !== 'GO') return EXIT_BEFORE_GO;
  const parsed = PublicationManifestSchema.safeParse(
    JSON.parse(readFileSync(args.manifest, 'utf8'))
  );
  if (!parsed.success) {
    const first = parsed.error.issues[0];
    report({
      outcome: 'failed',
      code: 'manifest_invalid',
      detail: `${first.path.join('.') || 'root'}: ${first.message}`,
    });
    return EXIT_FAILED;
  }
  const rendered = renderPublicationHtml(parsed.data, args.manifestHash);
  const htmlPath = args.format === 'html' ? args.out : path.join(args.work, 'document.html');
  writeFileSync(htmlPath, rendered.html);
  const browser = args.format === 'pdf' ? chromiumVersion() : null;
  if (args.format === 'pdf') printPdf(htmlPath, args.out, args.work);
  report({
    outcome: 'rendered',
    bytes: statSync(args.out).size,
    charts: rendered.chartCount,
    echarts: rendered.echartsVersion,
    browser,
    node: process.version,
  });
  return 0;
}

async function main(): Promise<number> {
  const args = parseArgs(process.argv.slice(2));
  if (args.probe) return probe(args.work);
  try {
    return await render(args);
  } catch (error) {
    const failure = error as NodeJS.ErrnoException & { code?: string };
    const code =
      failure.code === 'EFBIG'
        ? 'output_too_large'
        : failure.code === 'browser_failed'
          ? 'browser_failed'
          : 'render_failed';
    report({ outcome: 'failed', code, detail: String(failure.message).slice(0, 800) });
    return EXIT_FAILED;
  }
}

main().then(
  (status) => process.exit(status),
  (error) => {
    report({ outcome: 'failed', code: 'render_failed', detail: String(error).slice(0, 800) });
    process.exit(EXIT_FAILED);
  }
);
