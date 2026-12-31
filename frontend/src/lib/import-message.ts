import { displayableError } from './error-utils';
import messages from './import-messages.json';

import instrumentMessages from './instrument-messages.json';

const catalog: Readonly<Record<string, string>> = { ...messages, ...instrumentMessages };

export function importMessage(code: string | null | undefined, detail?: string | null) {
  const entry = code && Object.hasOwn(catalog, code) ? catalog[code] : catalog.upload_refused;
  const [reason, action] = entry.split('\n');
  return { reason: detail && displayableError(detail) ? detail : reason, action };
}

export function importText(code: string | null | undefined, detail?: string | null) {
  const { reason, action } = importMessage(code, detail);
  return `${reason} ${action}`;
}
