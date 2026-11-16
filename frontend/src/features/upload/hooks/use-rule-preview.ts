'use client';

import { keepPreviousData, queryOptions, skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useUnitList } from '@/features/runs/hooks/use-unit-symbols';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import type { ChannelRules } from '@/lib/validation/source-profiles.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type ChannelChoice, choicesFor, rulesOf, unitMissing } from '../lib/channel-choices';

const NO_RULES: ChannelRules = {};
const EVERY_CHANNEL = () => true;

/**
 * Previews a staged file under a layout and channel rules: the `kept` rules, and those a
 * person sets on each editable series the file holds under the kept rules alone.
 */
export function useRulePreview(
  stagedId: string | null,
  layout: LayoutFields | null,
  zone: string | null,
  {
    kept = NO_RULES,
    editable = EVERY_CHANNEL,
  }: { kept?: ChannelRules; editable?: (channel: string) => boolean } = {}
) {
  const { scopeKey } = useCurrentUser();
  const [edits, setEdits] = useState<Readonly<Record<string, ChannelChoice>>>({});

  const previewUnder = (channels: ChannelRules) =>
    queryOptions({
      queryKey: ['source-file-preview', scopeKey, stagedId, layout, channels, zone],
      queryFn:
        stagedId === null || layout === null
          ? skipToken
          : async ({ signal }) => ({
              profile: layout,
              channels,
              preview: await sourceFilesAPI.preview(
                stagedId,
                { layout_profile: layout, channels, timezone: zone },
                { signal }
              ),
            }),
      placeholderData: keepPreviousData,
      retry: false,
    });

  // The series a person sets rules on come from the preview without them, so a rule never
  // changes which channels are offered.
  const listing = useQuery(previewUnder(kept));
  const series = listing.data && !listing.isPlaceholderData ? listing.data.preview.series : [];
  const choices = choicesFor(series, edits, editable);
  const preview = useQuery(previewUnder({ ...kept, ...rulesOf(choices) }));
  const units = useUnitList();

  return {
    preview,
    choices,
    unitMissing: unitMissing(choices, new Set(units?.map((unit) => unit.id))),
    choose: (channel: string, choice: ChannelChoice | null) =>
      setEdits((current) =>
        choice === null
          ? Object.fromEntries(Object.entries(current).filter(([key]) => key !== channel))
          : { ...current, [channel]: choice }
      ),
  };
}

export type RulePreview = ReturnType<typeof useRulePreview>;
