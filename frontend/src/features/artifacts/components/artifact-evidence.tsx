import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { ChoiceDetails } from '@/components/choice-details';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type { AnalysisChoicesRead } from '@/lib/api/endpoints/analysis-choices';
import type { ArtifactChoiceEvidence } from '@/lib/api/endpoints/artifacts';
import { useChartTheme, useSlotColor } from '@/lib/chart-theme';
import { choiceLabel, choiceOrigin } from '@/lib/choice-display';
import { dynamic } from '@/lib/dynamic';
import { logError } from '@/lib/error-utils';
import { formatCount } from '@/lib/format-number';
import type {
  ArtifactRendering,
  EvidenceRenderOptions,
  RenderChart,
  RenderFact,
  RenderNotice,
  RenderStatus,
  RenderTable,
} from '@/lib/render/artifact-rendering';
import { cohortConditionGroups } from '@/lib/run-styles';
import { toast } from '@/lib/toast';
import { cn } from '@/lib/utils';
import type { NarrativeBlock, NarrativeInline } from '@/lib/validation/artifacts.schema';

// ECharts is the largest module on this route and only the timeseries kind draws one.
const ArtifactChartCanvas = dynamic(() => import('./artifact-chart-canvas'), {
  loading: () => <Skeleton className="h-80 w-full" />,
});

const EffectsEvidence = dynamic(
  () => import('@/features/experiments/index').then(({ EffectsView }) => EffectsView),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);

const TreatmentComparisonEvidence = dynamic(
  () =>
    import('@/features/comparison/index').then(
      ({ SavedTreatmentComparison }) => SavedTreatmentComparison
    ),
  { loading: () => <Skeleton className="h-80 w-full" /> }
);

export function StatusPill({ status }: { status: RenderStatus }) {
  return (
    <Badge variant="status" tone={status.tone} title={status.detail ?? undefined}>
      <span aria-hidden="true">{status.glyph}</span>
      {status.label}
    </Badge>
  );
}

export function EvidenceNotices({ notices }: { notices: readonly RenderNotice[] }) {
  if (notices.length === 0) return null;
  return (
    <ul aria-label="Evidence notices" className="space-y-2">
      {notices.map((notice) => (
        <li key={notice.code} className="flex flex-wrap items-start gap-2 text-sm">
          <StatusPill status={notice.status} />
          <span className="min-w-0 flex-1">{notice.message}</span>
        </li>
      ))}
    </ul>
  );
}

const TABLE_PAGE = 50;

type ChoiceEvidenceProps = {
  choiceEvidence?: ArtifactChoiceEvidence | null;
  register?: AnalysisChoicesRead;
};

function ChoiceMarker({
  choiceEvidence,
  register,
  indices,
}: ChoiceEvidenceProps & { indices?: Iterable<number> }) {
  if (!choiceEvidence || !indices) return null;
  const records = Array.from(indices, (index) => choiceEvidence.choices[index].record);
  if (!records.length) return null;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" tabIndex={0} className="min-h-6">
          Non-default choices
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-72" sideOffset={4}>
        <ul>
          {records.map(({ key, value, origin }) => (
            <li key={JSON.stringify([key, value, origin])}>
              {choiceLabel(key, register)} · {choiceOrigin(origin, register?.labels)}
            </li>
          ))}
        </ul>
      </TooltipContent>
    </Tooltip>
  );
}

function RowProvenance({ run, facts }: { run: string; facts: readonly RenderFact[] }) {
  async function copyId({ label, value }: RenderFact) {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(`${label} ID copied`);
    } catch (error) {
      logError(error);
      toast.error('Could not copy the ID. Select it and copy it manually.');
    }
  }

  return (
    <Collapsible className="mt-1">
      <CollapsibleTrigger asChild>
        <Button type="button" variant="outline" size="xs" aria-label={`Provenance for ${run}`}>
          Provenance
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <dl className="mt-2 space-y-2 text-xs">
          {facts.map((fact) => (
            <div key={fact.label}>
              <dt className="text-muted-foreground">{fact.label}</dt>
              <dd className="flex flex-wrap items-center gap-x-1">
                <code className="wrap-anywhere">{fact.value}</code>
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  aria-label={`Copy ${fact.label} ID`}
                  onClick={() => void copyId(fact)}
                >
                  Copy
                </Button>
              </dd>
            </div>
          ))}
        </dl>
      </CollapsibleContent>
    </Collapsible>
  );
}

export function EvidenceTable({
  table,
  locale,
  choiceEvidence,
  register,
}: ChoiceEvidenceProps & { table: RenderTable; locale: string }) {
  const [shown, setShown] = useState(TABLE_PAGE);
  const rows = table.rows.slice(0, shown);
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <Table>
          <TableCaption className="sr-only">{table.caption}</TableCaption>
          <TableHeader>
            <TableRow>
              {table.columns.map((column) => (
                <TableHead
                  key={column.key}
                  scope="col"
                  className={cn(column.numeric && 'text-right')}
                >
                  {column.label}
                  {column.unit ? (
                    <span className="text-muted-foreground ml-1 font-normal">({column.unit})</span>
                  ) : null}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.key}>
                {row.cells.map((cell, index) => {
                  const numeric = table.columns[index].numeric;
                  const choices = cell.resultId && choiceEvidence?.values[cell.resultId];
                  return (
                    <TableCell
                      key={table.columns[index].key}
                      className={cn(
                        'align-top tabular-nums',
                        numeric && 'text-right font-mono',
                        cell.provenance && 'wrap-anywhere whitespace-normal'
                      )}
                    >
                      <span
                        className={cn(
                          'flex flex-wrap items-center gap-2',
                          numeric && 'justify-end'
                        )}
                      >
                        {cell.text ? <span>{cell.text}</span> : null}
                        {choices && (
                          <ChoiceMarker
                            choiceEvidence={choiceEvidence}
                            register={register}
                            indices={choices.record_indices}
                          />
                        )}
                        {cell.status ? <StatusPill status={cell.status} /> : null}
                      </span>
                      {cell.detail ? (
                        <span className="text-muted-foreground mt-1 block text-xs">
                          {cell.detail}
                        </span>
                      ) : null}
                      {cell.provenance ? (
                        <RowProvenance run={cell.text} facts={cell.provenance} />
                      ) : null}
                    </TableCell>
                  );
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {table.rows.length > shown ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="outline" size="sm" onClick={() => setShown((page) => page + TABLE_PAGE)}>
            Show more rows
          </Button>
          <span className="text-muted-foreground text-sm">
            Showing {formatCount(rows.length, locale)} of {formatCount(table.rows.length, locale)}
          </span>
        </div>
      ) : null}
      {table.rows.length === 0 ? (
        <p className="text-muted-foreground text-sm">This table has no rows.</p>
      ) : null}
    </div>
  );
}

function ChartLegend({
  chart,
  hidden,
  onToggle,
}: {
  chart: RenderChart;
  hidden: ReadonlySet<string>;
  onToggle: (seriesId: string) => void;
}) {
  const theme = useChartTheme();
  const slotColor = useSlotColor();
  return (
    <ul aria-label="Runs on this chart" className="flex flex-wrap gap-x-4 gap-y-1">
      {cohortConditionGroups(chart.series).map(({ key, condition, runs }) => {
        const entries = runs.map((series) => {
          const off = hidden.has(series.seriesId);
          return (
            <li key={series.seriesId}>
              <button
                type="button"
                aria-pressed={!off}
                onClick={() => onToggle(series.seriesId)}
                className={cn(
                  'flex items-center gap-1.5 text-xs',
                  off && 'text-muted-foreground line-through'
                )}
              >
                <LineSample
                  color={off ? theme.mutedForeground : slotColor(series.slot)}
                  dash={series.dash}
                />
                {series.name}
              </button>
            </li>
          );
        });
        return condition === null ? (
          entries
        ) : (
          <li key={key} className="min-w-0">
            <div role="group" aria-label={condition} className="space-y-1">
              <h4 className="text-xs font-medium text-muted-foreground">{condition}</h4>
              <ul className="flex flex-wrap gap-x-4 gap-y-1">{entries}</ul>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function EvidenceChart({ chart, render }: { chart: RenderChart; render: EvidenceRenderOptions }) {
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const drawn = useMemo(
    () =>
      hidden.size === 0
        ? chart
        : {
            ...chart,
            series: chart.series.filter((series) => !hidden.has(series.seriesId)),
          },
    [chart, hidden]
  );
  const toggle = (seriesId: string) =>
    setHidden((current) => {
      const next = new Set(current);
      if (!next.delete(seriesId)) next.add(seriesId);
      return next;
    });

  return (
    <section aria-label={`Chart: ${chart.metricLabel}`} className="space-y-2">
      <h3 className="font-medium">{chart.metricLabel}</h3>
      <ChartLegend chart={chart} hidden={hidden} onToggle={toggle} />
      <ArtifactChartCanvas chart={drawn} render={render} />
    </section>
  );
}

/** A citation without a label shows its position in the narrative's citation list. */
export type CitationNumbers = ReadonlyMap<string, number>;

function InlineNodes({
  nodes,
  numbers,
}: {
  nodes: readonly NarrativeInline[];
  numbers: CitationNumbers;
}) {
  return (
    <>
      {nodes.map((node, index) => {
        const key = `${node.type}:${index}`;
        if (node.type === 'text') return <span key={key}>{node.value}</span>;
        if (node.type === 'emphasis') {
          return node.strong ? (
            <strong key={key}>{node.value}</strong>
          ) : (
            <em key={key}>{node.value}</em>
          );
        }
        if (node.type === 'code') {
          return (
            // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
            <code key={key} className="bg-muted rounded px-1 font-mono text-[0.9em]">
              {node.value}
            </code>
          );
        }
        return (
          <sup key={key} className="text-muted-foreground ml-0.5">
            [{node.label ?? numbers.get(node.materialization_id)}]
          </sup>
        );
      })}
    </>
  );
}

function NarrativeBlockView({
  block,
  numbers,
}: {
  block: NarrativeBlock;
  numbers: CitationNumbers;
}) {
  if (block.type === 'heading') {
    const Heading = (['h2', 'h3', 'h4', 'h5'] as const)[block.level - 1];
    return (
      <Heading className="font-medium">
        <InlineNodes nodes={block.content} numbers={numbers} />
      </Heading>
    );
  }
  if (block.type === 'paragraph') {
    return (
      <p>
        <InlineNodes nodes={block.content} numbers={numbers} />
      </p>
    );
  }
  const List = block.ordered ? 'ol' : 'ul';
  return (
    <List className={cn('ml-5', block.ordered ? 'list-decimal' : 'list-disc')}>
      {block.items.map((item, index) => (
        <li key={`item:${index}`}>
          <InlineNodes nodes={item} numbers={numbers} />
        </li>
      ))}
    </List>
  );
}

export function NarrativeBlocks({
  blocks,
  numbers,
}: {
  blocks: readonly NarrativeBlock[];
  numbers: CitationNumbers;
}) {
  return blocks.map((block, index) => (
    <NarrativeBlockView key={`block:${index}`} block={block} numbers={numbers} />
  ));
}

export function ArtifactEvidence({
  rendering,
  render,
  reading = false,
  choiceEvidence,
  register,
}: ChoiceEvidenceProps & {
  rendering: ArtifactRendering;
  render: EvidenceRenderOptions;
  reading?: boolean;
}) {
  const citationNumbers = new Map(
    (rendering.narrative?.citations ?? []).map((citation, index) => [
      citation.materialization_id,
      index + 1,
    ])
  );
  return (
    <div className="space-y-6">
      <EvidenceNotices notices={rendering.notices} />
      {rendering.effects && <EffectsEvidence effects={{ responses: [rendering.effects] }} />}
      {rendering.treatmentComparison && (
        <TreatmentComparisonEvidence payload={rendering.treatmentComparison} />
      )}

      {rendering.kpi ? (
        <section aria-label="Reported statistic" className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {rendering.kpi.treatments?.length ? (
              <dl className="flex flex-wrap gap-x-8 gap-y-3">
                {rendering.kpi.treatments.map((row) => (
                  <div key={row.key} className="space-y-1">
                    <dt className="text-sm">{row.label}</dt>
                    <dd className="text-2xl font-medium tabular-nums">
                      {row.text}{' '}
                      <span className="text-sm font-normal">(n={row.eligibleCount})</span>
                    </dd>
                    {row.runLabels.length > 0 && (
                      <dd className="text-sm">{row.runLabels.join(', ')}</dd>
                    )}
                  </div>
                ))}
              </dl>
            ) : (
              <p className="wrap-anywhere text-3xl font-medium tabular-nums">
                {rendering.kpi.text}
                {rendering.kpi.runLabels.length > 0 && (
                  <span className="text-sm font-normal">
                    {' · '}
                    {rendering.kpi.runLabels.join(', ')}
                  </span>
                )}
              </p>
            )}
            {choiceEvidence && (
              <ChoiceMarker
                choiceEvidence={choiceEvidence}
                register={register}
                indices={
                  new Set(
                    Object.values(choiceEvidence.values).flatMap((value) => value.record_indices)
                  )
                }
              />
            )}
          </div>
          <p className="text-muted-foreground text-sm">
            {rendering.kpi.statistic} — {rendering.kpi.scope}
          </p>
          <StatusPill status={rendering.kpi.status} />
        </section>
      ) : null}

      {rendering.charts.map((chart) => (
        <EvidenceChart key={chart.key} chart={chart} render={render} />
      ))}

      {rendering.charts.length > 0 || rendering.treatmentComparison
        ? rendering.tables.map((table, index) => (
            <details key={rendering.charts[index]?.key ?? table.caption} className="text-sm">
              <summary className="cursor-pointer py-2 font-medium">
                Show data: {rendering.charts[index]?.metricLabel ?? table.caption}
              </summary>
              <EvidenceTable table={table} locale={render.locale} />
            </details>
          ))
        : rendering.tables.map((table) => (
            <EvidenceTable
              key={table.caption}
              table={table}
              locale={render.locale}
              choiceEvidence={choiceEvidence}
              register={register}
            />
          ))}

      {choiceEvidence && choiceEvidence.choices.length > 0 && (
        <ChoiceDetails
          choices={choiceEvidence.choices.map(({ record, value_count }) => ({
            ...record,
            value_count,
          }))}
          register={register}
        />
      )}

      {rendering.narrative ? (
        <section aria-label="Narrative" className="space-y-3 text-sm leading-relaxed">
          <NarrativeBlocks blocks={rendering.narrative.blocks} numbers={citationNumbers} />
          {rendering.narrative.citations.length > 0 ? (
            <div>
              <h3 className="text-muted-foreground text-xs">Cited artifacts</h3>
              <ul className="text-xs">
                {rendering.narrative.citations.map((citation, index) => (
                  <li key={citation.materialization_id}>
                    [{citation.label ?? index + 1}]{' '}
                    <Link
                      to="/artifacts/$id"
                      params={{ id: citation.artifact_id }}
                      className="underline"
                    >
                      Open artifact
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}

      {reading ? null : (
        <section aria-label="Provenance">
          <h3 className="text-muted-foreground mb-1 text-xs">Provenance</h3>
          <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {rendering.facts.map((fact) => (
              <div key={fact.label} className="min-w-0">
                <dt className="text-muted-foreground text-xs">{fact.label}</dt>
                <dd className="break-all">{fact.value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </div>
  );
}
