import type { paths } from '@/lib/api/generated/openapi';
import { problemCode } from '@/lib/api/problem';
import { humanizeCode } from '@/lib/status';

type UploadRefusal = paths['/api/upload']['post']['responses'][422]['content']['application/json'];
type AmbrRefusal = Extract<UploadRefusal, { detail: { code: `ambr_${string}` } }>['detail'];

const CHANNEL_REASONS: Readonly<Record<string, string>> = {
  ambr_channel_definition_conflict: 'the catalog defines it more than once, differently',
  ambr_channel_not_in_catalog: 'not in the station catalog',
  ambr_channel_property: 'a property, not a measurement',
  ambr_channel_setpoint: 'a setpoint, not a measurement',
  ambr_channel_not_present_value: 'not a present value',
  ambr_channel_text_payload: 'holds text, not numbers',
  ambr_channel_not_numeric: 'not numeric',
  ambr_channel_extend_points_forward: 'repeats its last value forward',
  ambr_channel_mode_unsupported: 'its recording mode is not read',
  ambr_channel_unitless: 'states no unit',
  ambr_channel_not_in_package: 'no history file in the ZIP',
};

/** Why a station channel with this `ambr_channel_*` code is not imported. */
export function channelReason(code: string): string {
  return Object.hasOwn(CHANNEL_REASONS, code) ? CHANNEL_REASONS[code] : humanizeCode(code);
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
    return `${detail.message}. Refused: ${channels.join('; ')}.`;
  }
  if ('duplicates' in detail) return `${detail.message}: ${detail.duplicates.join(', ')}.`;
  if ('member' in detail) return named(detail.message, detail.member);
  if ('basename' in detail) return named(detail.message, detail.basename);
  return `${detail.message}.`;
}
