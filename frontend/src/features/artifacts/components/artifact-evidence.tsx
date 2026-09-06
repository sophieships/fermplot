'use client';

import dynamic from 'next/dynamic';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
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
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import type {
  ArtifactRendering,
  RenderNotice,
  RenderStatus,
  RenderTable,
} from '@/lib/render/artifact-rendering';
import type { NarrativeBlock, NarrativeInline } from '@/lib/validation/artifacts.schema';
import { cn } from '@/lib/utils';

// ECharts is the largest module on this route and only the timeseries kind draws one.
const ArtifactChartCanvas = dynamic(() => import('./artifact-chart-canvas'), {
  ssr: false,
  loading: () => <Skeleton style={{ height: PANEL_CHART_HEIGHT_PX }} className="w-full" />,
});

const TONE_CLASS: Record<RenderStatus['tone'], string> = {
  neutral: 'text-status-neutral bg-status-neutral-bg border-current/25',
  caution: 'text-warning bg-warning-bg border-current/25',
  blocked: 'text-error bg-error-bg border-current/25',
};

export function StatusPill({ status }: { status: RenderStatus }) {
  return (
    <Badge variant="status" className={TONE_CLASS[status.tone]} title={status.detail ?? undefined}>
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

export function EvidenceTable({ table }: { table: RenderTable }) {
  const [shown, setShown] = useState(TABLE_PAGE);
  const rows = table.rows.slice(0, shown);
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <Table>
          <TableCaption className="text-left">{table.caption}</TableCaption>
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
                {row.cells.map((cell, index) => (
                  <TableCell
                    key={table.columns[index].key}
                    className={cn(
                      'align-top',
                      table.columns[index].numeric && 'text-right font-mono tabular-nums'
                    )}
                  >
                    <span className="flex flex-wrap items-center justify-end gap-2">
                      {cell.text ? <span className="break-all">{cell.text}</span> : null}
                      {cell.status ? <StatusPill status={cell.status} /> : null}
                    </span>
                    {cell.detail ? (
                      <span className="text-muted-foreground mt-1 block text-xs break-all">
                        {cell.detail}
                      </span>
                    ) : null}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {table.rows.length > shown ? (
        <Button variant="outline" size="sm" onClick={() => setShown((count) => count + TABLE_PAGE)}>
          Show more rows ({table.rows.length - shown} remaining)
        </Button>
      ) : null}
      {table.rows.length === 0 ? (
        <p className="text-muted-foreground text-sm">This table has no rows.</p>
      ) : null}
    </div>
  );
}

function InlineNodes({ nodes }: { nodes: readonly NarrativeInline[] }) {
  return (
    <>
      {nodes.map((node, index) => {
        const key = `${node.type}:${index}`;
        if (node.type === 'text') return <span key={key}>{node.value}</span>;
        if (node.type === 'emphasis') {
          return node.strong ? <strong key={key}>{node.value}</strong> : <em key={key}>{node.value}</em>;
        }
        if (node.type === 'code') {
          return (
            <code key={key} className="bg-muted rounded px-1 font-mono text-[0.9em]">
              {node.value}
            </code>
          );
        }
        return (
          <sup key={key} className="text-muted-foreground ml-0.5">
            [{node.label ?? node.materialization_id}]
          </sup>
        );
      })}
    </>
  );
}

function NarrativeBlockView({ block }: { block: NarrativeBlock }) {
  if (block.type === 'heading') {
    const Heading = (['h2', 'h3', 'h4', 'h5'] as const)[block.level - 1];
    return (
      <Heading className="font-medium">
        <InlineNodes nodes={block.content} />
      </Heading>
    );
  }
  if (block.type === 'paragraph') {
    return (
      <p>
        <InlineNodes nodes={block.content} />
      </p>
    );
  }
  const List = block.ordered ? 'ol' : 'ul';
  return (
    <List className={cn('ml-5', block.ordered ? 'list-decimal' : 'list-disc')}>
      {block.items.map((item, index) => (
        <li key={`item:${index}`}>
          <InlineNodes nodes={item} />
        </li>
      ))}
    </List>
  );
}

export function ArtifactEvidence({
  rendering,
  chartWidth,
  locale,
  profile,
}: {
  rendering: ArtifactRendering;
  chartWidth: number;
  locale: string;
  profile: string;
}) {
  return (
    <div className="space-y-6">
      <EvidenceNotices notices={rendering.notices} />

      {rendering.kpi ? (
        <section aria-label="Reported statistic" className="space-y-1">
          <p className="text-3xl font-medium tabular-nums">{rendering.kpi.text}</p>
          <p className="text-muted-foreground text-sm">
            {rendering.kpi.statistic} — {rendering.kpi.scope}
          </p>
          <StatusPill status={rendering.kpi.status} />
        </section>
      ) : null}

      {rendering.charts.map((chart, index) => (
        <section key={chart.key} aria-label={`Chart: ${chart.metricName}`} className="space-y-2">
          <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h3 className="font-medium">{chart.metricName}</h3>
            <span className="text-muted-foreground text-xs">
              {chart.unit ?? 'no unit'} · frame {chart.frame}
              {chart.anchorEventType ? ` anchored to ${chart.anchorEventType}` : ''} · quality{' '}
              {chart.qualityFilter.join(', ')}
            </span>
          </header>
          <ArtifactChartCanvas
            chart={chart}
            width={chartWidth}
            locale={locale}
            profile={profile}
          />
          <EvidenceTable table={rendering.tables[index]} />
        </section>
      ))}

      {rendering.charts.length === 0
        ? rendering.tables.map((table) => <EvidenceTable key={table.caption} table={table} />)
        : null}

      {rendering.narrative ? (
        <section aria-label="Narrative" className="space-y-3 text-sm leading-relaxed">
          {rendering.narrative.blocks.map((block, index) => (
            <NarrativeBlockView key={`block:${index}`} block={block} />
          ))}
          {rendering.narrative.citations.length > 0 ? (
            <div>
              <h3 className="text-muted-foreground text-xs">Cited evidence</h3>
              <ul className="text-xs">
                {rendering.narrative.citations.map((citation) => (
                  <li key={citation.materialization_id} className="break-all">
                    [{citation.label ?? citation.materialization_id}] materialization{' '}
                    {citation.materialization_id} of artifact {citation.artifact_id}, payload{' '}
                    {citation.payload_hash}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}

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
    </div>
  );
}
