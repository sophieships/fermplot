'use client';

import { IconDownload, IconFilter, IconSearch, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { runStatusMeta } from '@/lib/status';
import type { RunFacets } from '@/lib/validation/runs.schema';
import { experimentIdLabel } from '../lib/run-utils';
import { type GroupingOption, RunStatus, type RunsFilterState } from '../types';

interface RunsFiltersProps {
  filters: RunsFilterState;
  onFiltersChange: (filters: Partial<RunsFilterState>) => void;
  groupBy: GroupingOption;
  onGroupByChange: (groupBy: GroupingOption) => void;
  facets?: RunFacets;
  rangeStart: number;
  rangeEnd: number;
  filteredTotal: number;
  onExport: () => void;
  showExport: boolean;
  /** The filtered experiment's name, when it is known; the chip falls back to its id. */
  experimentName?: string;
}

export function RunsFilters({
  filters,
  onFiltersChange,
  groupBy,
  onGroupByChange,
  facets,
  rangeStart,
  rangeEnd,
  filteredTotal,
  onExport,
  showExport,
  experimentName,
}: RunsFiltersProps) {
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const handleSearchChange = (value: string) => {
    onFiltersChange({ searchQuery: value });
  };

  const handleClearFilters = () => {
    onFiltersChange({
      status: 'all',
      searchQuery: '',
      program: '',
      site: '',
      scaleL: '',
      modelKey: '',
      anomalyProfile: '',
      tag: '',
      organism: '',
      product: '',
      campaign: '',
      experimentId: '',
    });
  };

  const hasActiveFilters =
    filters.status !== 'all' ||
    filters.searchQuery.length > 0 ||
    filters.program.length > 0 ||
    filters.site.length > 0 ||
    Boolean(filters.scaleL) ||
    filters.modelKey.length > 0 ||
    filters.anomalyProfile.length > 0 ||
    filters.tag.length > 0 ||
    Boolean(filters.organism) ||
    Boolean(filters.product) ||
    Boolean(filters.campaign) ||
    Boolean(filters.experimentId);

  const facetOptions = (field: 'program' | 'site' | 'model_key' | 'anomaly_profile') =>
    (facets?.[field].buckets ?? [])
      .map((bucket) => bucket.value)
      .filter((value): value is string => typeof value === 'string');

  // The only numeric discovery facet: its buckets arrive as numbers (2, 15, 250, 2000)
  // where every other field's arrive as strings.
  const scaleOptions = (facets?.scale_l.buckets ?? [])
    .map((bucket) => bucket.value)
    .filter((value): value is number => typeof value === 'number');

  return (
    <div className="space-y-2">
      <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-2 justify-between">
        <div className="flex flex-col sm:flex-row sm:flex-wrap gap-2 flex-1">
          <div className="relative flex-1 min-w-[200px] max-w-md lg:max-w-lg xl:max-w-xl">
            <IconSearch className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground h-4 w-4" />
            <Input
              placeholder="Search runs..."
              value={filters.searchQuery}
              onChange={(e) => handleSearchChange(e.target.value)}
              className="pl-9"
            />
          </div>

          <Select
            value={filters.status}
            onValueChange={(value) => onFiltersChange({ status: value as RunStatus | 'all' })}
          >
            <SelectTrigger className="w-[140px] lg:w-[150px]">
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Status</SelectItem>
              <SelectItem value={RunStatus.PENDING}>Pending</SelectItem>
              <SelectItem value={RunStatus.RUNNING}>Running</SelectItem>
              <SelectItem value={RunStatus.COMPLETED}>Completed</SelectItem>
              <SelectItem value={RunStatus.FAILED}>Failed</SelectItem>
              <SelectItem value={RunStatus.ABORTED}>Aborted</SelectItem>
              {/* The list hides archived runs unless this status is asked for by name
                  (`_apply_run_discovery_filters`, backend/app/api/endpoints/runs.py:280-286),
                  so without this option an archived run cannot be found to restore.

                  Draft is here because `use-runs-filters.ts` derives the statuses it will
                  accept from `Object.values(RunStatus)`: without an item to match, a
                  `?status=draft` URL would filter the list while this trigger fell back to
                  its placeholder, hiding the very filter that was applied. */}
              <SelectItem value={RunStatus.DRAFT}>Draft</SelectItem>
              <SelectItem value={RunStatus.ARCHIVED}>Archived</SelectItem>
            </SelectContent>
          </Select>

          <Select
            value={groupBy}
            onValueChange={(value) => onGroupByChange(value as GroupingOption)}
          >
            <SelectTrigger className="w-[160px] lg:w-[170px]">
              <SelectValue placeholder="Group by..." />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="experiment">Group by Experiment</SelectItem>
              <SelectItem value="status">Group by Status</SelectItem>
              <SelectItem value="none">No Grouping</SelectItem>
            </SelectContent>
          </Select>

          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowMoreFilters((shown) => !shown)}
            aria-expanded={showMoreFilters}
            aria-controls="run-discovery-filters"
          >
            <IconFilter className="h-4 w-4 mr-1" />
            More filters
          </Button>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 shrink-0">
          <p className="text-sm text-muted-foreground whitespace-nowrap">
            {filteredTotal === 0
              ? 'No matching runs'
              : `Showing ${rangeStart}–${rangeEnd} of ${filteredTotal}`}
          </p>
          {showExport && (
            // Icon-only below `sm`: the count beside it does not wrap, so the
            // label is what pushes this row past a phone. Icon-only where the
            // selection toolbar's exports keep a visible CSV/JSON, because this
            // bar has one export and so one download glyph -- there is nothing
            // here to confuse it with.
            <Button variant="outline" size="sm" onClick={onExport} aria-label="Export CSV">
              <IconDownload className="h-4 w-4 sm:mr-2" />
              <span className="hidden sm:inline">Export CSV</span>
            </Button>
          )}
        </div>
      </div>

      {showMoreFilters && (
        // Six equal tracks that wrap together. The selects are shadcn triggers, which
        // are `w-fit` by default, so each one used to be as wide as its own longest
        // option -- "All sites" beside "All anomaly profiles" -- and the tag input, the
        // only full-width control, ended up alone against the right edge.
        <div
          id="run-discovery-filters"
          className="grid grid-cols-1 gap-3 rounded-lg border bg-muted/20 p-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6"
        >
          {(
            [
              ['program', 'program', 'All programs'],
              ['site', 'site', 'All sites'],
              ['modelKey', 'model_key', 'All models'],
              ['anomalyProfile', 'anomaly_profile', 'All anomaly profiles'],
            ] as const
          ).map(([filterKey, facetKey, allLabel]) => (
            <Select
              key={filterKey}
              value={filters[filterKey] || 'all'}
              onValueChange={(value) =>
                onFiltersChange({ [filterKey]: value === 'all' ? '' : value })
              }
            >
              <SelectTrigger aria-label={allLabel} className="w-full min-w-0">
                <SelectValue placeholder={allLabel} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{allLabel}</SelectItem>
                {facetOptions(facetKey).map((value) => (
                  <SelectItem key={value} value={value}>
                    {value}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ))}
          {/* Not part of the loop above: the value is a number and the option text carries
              its unit, where the string facets print their value as it arrives. */}
          <Select
            value={filters.scaleL || 'all'}
            onValueChange={(value) => onFiltersChange({ scaleL: value === 'all' ? '' : value })}
          >
            <SelectTrigger aria-label="All scales" className="w-full min-w-0">
              <SelectValue placeholder="All scales" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All scales</SelectItem>
              {scaleOptions.map((value) => (
                <SelectItem key={value} value={String(value)}>
                  {value} L
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Input
            aria-label="Filter by tag"
            className="w-full min-w-0"
            placeholder="Tag (exact match)"
            value={filters.tag}
            onChange={(event) => onFiltersChange({ tag: event.target.value })}
          />
        </div>
      )}

      {hasActiveFilters && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            {filters.status !== 'all' && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Status: {runStatusMeta(filters.status).label}</span>
                <button
                  type="button"
                  aria-label="Clear status filter"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ status: 'all' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {filters.searchQuery && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Search: &ldquo;{filters.searchQuery}&rdquo;</span>
                <button
                  type="button"
                  aria-label="Clear search query"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ searchQuery: '' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {filters.experimentId && (
              <Badge variant="outline" className="pl-2 pr-1">
                {/* Not part of the generic chip list below: those chips print the filter
                    value itself, and this one prints a name for a UUID. */}
                <span>Experiment: {experimentName ?? experimentIdLabel(filters.experimentId)}</span>
                <button
                  type="button"
                  aria-label="Clear experiment filter"
                  className="ml-1 rounded p-0.5 hover:bg-accent/50"
                  onClick={() => onFiltersChange({ experimentId: '' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {filters.scaleL && (
              // Also outside the generic chip list: those print the filter value alone,
              // and a scale without its unit reads as a count of something.
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Scale: {filters.scaleL} L</span>
                <button
                  type="button"
                  aria-label="Clear scale filter"
                  className="ml-1 rounded p-0.5 hover:bg-accent/50"
                  onClick={() => onFiltersChange({ scaleL: '' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {(
              [
                ['program', 'Program'],
                ['site', 'Site'],
                ['modelKey', 'Model'],
                ['anomalyProfile', 'Anomaly'],
                ['tag', 'Tag'],
                ['organism', 'Organism'],
                ['product', 'Product'],
                ['campaign', 'Campaign'],
              ] as const
            ).map(
              ([key, label]) =>
                filters[key] && (
                  <Badge key={key} variant="outline" className="pl-2 pr-1">
                    <span>
                      {label}: {filters[key]}
                    </span>
                    <button
                      type="button"
                      aria-label={`Clear ${label.toLowerCase()} filter`}
                      className="ml-1 rounded p-0.5 hover:bg-accent/50"
                      onClick={() => onFiltersChange({ [key]: '' })}
                    >
                      <IconX className="h-3 w-3" />
                    </button>
                  </Badge>
                )
            )}
          </div>
          <Button variant="ghost" size="sm" onClick={handleClearFilters} className="text-xs">
            <IconX className="h-3 w-3 mr-1" />
            Clear all
          </Button>
        </div>
      )}
    </div>
  );
}
