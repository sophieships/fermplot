import { keepPreviousData, queryOptions, skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useUnitList } from '@/hooks/use-unit-symbols';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type ChannelChoice, choicesFor, rulesOf, unitMissing } from '../lib/channel-choices';

import { type SavedLayout, trackReview, useReplaceReview } from './source-review';

const NO_RULES: ChannelRules = {};
const NO_EDITS: Readonly<Record<string, ChannelChoice>> = {};
const EVERY_CHANNEL = () => true;

export function previewOptions(
  scopeKey: string,
  stagedId: string | null,
  layout: LayoutFields | null,
  channels: ChannelRules,
  zone: string | null
) {
  return queryOptions({
    queryKey: ['source-file-preview', scopeKey, stagedId, layout, channels, zone],
    queryFn:
      stagedId === null || layout === null
        ? skipToken
        : async ({ signal, client, queryKey }) => {
            const read = (offset?: number) =>
              sourceFilesAPI.preview(
                stagedId,
                { layout_profile: layout, channels, timezone: zone, omission_offset: offset },
                { signal },
                trackReview(client, scopeKey, stagedId, offset ? [...queryKey, offset] : queryKey)
              );
            return {
              profile: layout,
              channels,
              preview: await read(),
              loadOmissions: async (offset: number) => (await read(offset)).accounting?.omissions,
            };
          },
    retry: false,
  });
}

/**
 * Previews a staged file under a layout and channel rules: the `kept` rules, and those a
 * person sets on the series the file holds under the kept rules alone: each editable one,
 * and each whose kept rule conflicts with the file's unit or setpoint label.
 */
export function useRulePreview(
  stagedId: string | null,
  layout: LayoutFields | null,
  zone: string | null,
  {
    kept = NO_RULES,
    editable = EVERY_CHANNEL,
    repair = false,
    initialEdits,
  }: {
    initialEdits?: SavedLayout['edited'];
    kept?: ChannelRules;
    editable?: (channel: string) => boolean;
    repair?: boolean;
  } = {}
) {
  const { scopeKey } = useCurrentUser();
  const replaceReview = useReplaceReview(scopeKey, stagedId);
  const [edited, setEdited] = useState<
    Readonly<Record<string, Readonly<Record<string, ChannelChoice>>>>
  >(initialEdits ?? {});
  // A channel name on another sheet or under another header is another column, so edits
  // stay with the table they were made on.
  const table = JSON.stringify([layout?.container, layout?.header]);
  const edits = edited[table] ?? NO_EDITS;

  const previewUnder = (channels: ChannelRules) => ({
    ...previewOptions(scopeKey, stagedId, layout, channels, zone),
    placeholderData: keepPreviousData,
  });

  // The series a person sets rules on come from the preview without them, so a rule never
  // changes which channels are offered.
  const listing = useQuery({ ...previewUnder(kept), staleTime: Number.POSITIVE_INFINITY });
  const invalidRule =
    repair &&
    isAPIError(listing.error) &&
    problemCode(listing.error.body) === 'channel_rule_invalid';
  const withoutInvalidRules = useQuery({
    ...previewUnder(
      Object.fromEntries(Object.entries(kept).filter(([channel]) => !editable(channel)))
    ),
    enabled: invalidRule,
  });
  const read = invalidRule ? withoutInvalidRules : listing;
  const shown = read.isPlaceholderData ? undefined : read.data;
  const series = shown?.preview.series ?? [];
  const contradicted = new Set(
    series
      .filter(
        (entry) =>
          entry.withheld === 'layout_unit_conflict' ||
          entry.withheld === 'channel_rule_setpoint_mismatch'
      )
      .map((entry) => entry.channel)
  );
  const choices = choicesFor(
    series,
    edits,
    (channel) => editable(channel) || (!repair && contradicted.has(channel)),
    repair
      ? (row) => {
          const old = kept[row.channel];
          const binding = row.binding?.metric;
          return {
            action: 'metric',
            metric: old?.action === 'metric' && old.metric_id === binding?.id ? binding : null,
            unitId: old?.action === 'metric' ? (old.unit_id ?? null) : null,
          };
        }
      : undefined
  );
  const changed = new Map(
    [...choices].filter(
      ([channel, choice]) =>
        Object.hasOwn(edits, channel) ||
        (!repair && choice.action === 'metric' && choice.unitId !== null)
    )
  );
  const adjusted = useQuery({
    ...previewUnder({ ...kept, ...rulesOf(changed) }),
    enabled: !!shown && changed.size > 0,
  });
  const preview = shown && changed.size ? adjusted : read;
  const units = useUnitList();

  return {
    preview,
    listing: shown,
    edited,
    choices,
    unitMissing: unitMissing(changed, new Set(units?.map((unit) => unit.id))),
    choose: (channel: string, choice: ChannelChoice | null) => {
      replaceReview();
      setEdited((current) => {
        const mine = current[table] ?? NO_EDITS;
        return {
          ...current,
          [table]:
            choice === null
              ? Object.fromEntries(Object.entries(mine).filter(([key]) => key !== channel))
              : { ...mine, [channel]: choice },
        };
      });
    },
  };
}

export type RulePreview = ReturnType<typeof useRulePreview>;
