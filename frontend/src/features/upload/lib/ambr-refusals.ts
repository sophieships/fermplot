import type { paths } from '@/lib/api/generated/openapi';
import { problemCode } from '@/lib/api/problem';
import { importText } from '@/lib/import-message';

type UploadRefusal = paths['/api/upload']['post']['responses'][422]['content']['application/json'];
type AmbrRefusal = Extract<UploadRefusal, { detail: { code: `ambr_${string}` } }>['detail'];

export function channelReason(code: string): string {
  return importText(code);
}

function named(message: string, name: string): string {
  return message.includes(name) ? `${message}.` : `${message}: ${name}.`;
}

/** The text of an `ambr_*` refusal of a station upload or read, or null for any other body. */
export function ambrRefusalText(body: unknown): string | null {
  if (!problemCode(body)?.startsWith('ambr_')) return null;
  const detail = (body as { detail: AmbrRefusal }).detail;
  if ('refused_channels' in detail && detail.refused_channels.length > 0) {
    const channels = detail.refused_channels.map(
      (channel) => `${channel.variable_key}: ${channelReason(channel.code)}`
    );
    return `${detail.message}. ${channels.join('; ')}`;
  }
  const reason =
    'duplicates' in detail
      ? `${detail.message}: ${detail.duplicates.join(', ')}.`
      : 'member' in detail
        ? named(detail.message, detail.member)
        : 'basename' in detail
          ? named(detail.message, detail.basename)
          : undefined;
  return importText(detail.code, reason);
}
