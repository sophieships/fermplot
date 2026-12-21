import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useId, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import {
  type AdoptedDesign,
  designHistory,
  type SizingRecord,
} from '@/lib/api/endpoints/design-planner';
import { isAccessRefusal } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { formatTimestamp } from '@/lib/format-timestamp';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';
import { plannerResponseLabel } from '../lib/planner-draft';
import { DesignUnavailable } from './design-controls';
import { AdoptionEvidence, decisionLabel } from './design-planner-adoption';
import { MixedLosses } from './design-planner-mixed';
import { ComparisonDetails, PowerCells, powerHeaders, scoreRows } from './design-planner-results';
import {
  columnHeaders,
  type PlannerColumn,
  PlannerTable,
  SheetSettings,
} from './design-planner-table';

function SavedScores({
  record,
  responseLabel,
}: {
  record: Exclude<AdoptedDesign, SizingRecord>;
  responseLabel: string;
}) {
  const { proposal, existing_count, request } = record;
  const rows = scoreRows(record, [proposal], true);
  return (
    <>
      <PlannerTable title="Saved power and loss estimates" headers={['Design', ...powerHeaders]}>
        {rows.map(({ label, metrics }) => (
          <tr key={label} className="bg-card">
            <th scope="row" className="max-w-48 whitespace-pre-wrap wrap-anywhere">
              {label}
            </th>
            <PowerCells metrics={metrics} />
          </tr>
        ))}
      </PlannerTable>
      <ComparisonDetails
        proposals={[proposal]}
        rows={rows}
        followUp={!!existing_count}
        quadratic={request.model === 'full_quadratic'}
        responseLabel={responseLabel}
      />
    </>
  );
}

function Decision({ experimentId, record }: { experimentId: string; record: AdoptedDesign }) {
  const { request, proposal, factor_labels, response_labels, response_unit_symbol } = record;
  const sized = 'policy' in record;
  const response_scale = sized ? record.request.analysis_scale : record.response_scale;
  const categorical = !sized && record.request.categorical;
  const { response_id } = request;
  const columns: PlannerColumn[] = request.factors.map(({ factor_id }) => ({
    id: factor_id,
    name: factor_labels[factor_id],
    kind: 'numeric',
  }));
  if (categorical)
    columns.push({
      id: categorical.factor_id,
      name: factor_labels[categorical.factor_id],
      kind: 'categorical',
    });
  const responseLabel = plannerResponseLabel(
    response_id && response_scale
      ? {
          label: response_labels[response_id],
          unit_symbol: response_unit_symbol,
          scale: response_scale,
        }
      : undefined,
    response_scale
  );
  return (
    <div className="min-w-0 space-y-3 border-t pt-3">
      <AdoptionEvidence {...record} columns={columns} responseLabel={responseLabel} />
      {!sized && (
        <div className="space-y-1 text-xs tabular-nums">
          <div>
            {record.existing_count} of {request.capacity} slots in use before adoption ·{' '}
            {request.reserve ?? 0} set aside in the comparison · {record.remaining_capacity} left
          </div>
          {record.existing_count > 0 && (
            <div>
              Baseline · {record.contributing_count} contributing ·{' '}
              {record.proposal.shared_settings} shared settings · {record.pending_unit_ids.length}{' '}
              pending · {record.missing_unit_ids.length} missing results
            </div>
          )}
        </div>
      )}
      <SheetSettings
        title="Adopted settings"
        columns={columns}
        runs={proposal.runs}
        axes={request.factors}
        unitIds={record.added_unit_ids}
      />
      {!sized &&
        (record.proposal.mixed ? (
          <MixedLosses factors={columns} metrics={record.proposal.mixed} />
        ) : (
          <SavedScores record={record} responseLabel={responseLabel} />
        ))}
      {!sized && record.missing_settings.length > 0 && (
        <PlannerTable
          title="Settings without a contributing replicate"
          headers={['Missing setting', ...columnHeaders(columns)]}
        >
          {record.missing_settings.map((settings, i) => (
            <tr className="bg-card" key={i}>
              <th scope="row">{i + 1}</th>
              {columns.map(({ id }) => (
                <td className="font-mono whitespace-nowrap" key={id}>
                  {settings[id]}
                </td>
              ))}
            </tr>
          ))}
        </PlannerTable>
      )}
      <div className="space-y-1 border-t pt-3">
        <h5 className="font-medium">Analysis plan revisions</h5>
        <dl className="grid gap-x-3 gap-y-1 text-xs sm:grid-cols-[auto_minmax(0,1fr)] [&_dd]:font-mono [&_dt]:text-muted-foreground">
          <dt>Previous</dt>
          <dd>{record.prior_revision_id}</dd>
          <dt>Adopted</dt>
          <dd>{record.revision_id}</dd>
        </dl>
        {Object.entries(record.prior_captures).map(([id, capture]) => (
          <Link
            key={capture}
            to="/experiments/$id"
            params={{ id: experimentId }}
            search={{ tab: 'results', effectsCapture: capture }}
            className="block py-1 text-primary underline underline-offset-4"
          >
            {response_labels[id]} Effects before adoption
          </Link>
        ))}
      </div>
      <details className="space-y-2">
        <summary className="cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring">
          {sized ? 'Sizing' : 'Comparison'} inputs and references
        </summary>
        <PlannerTable title="Saved numeric ranges" headers={['Factor', 'Low', 'High', 'Increment']}>
          {request.factors.map(({ factor_id, low, high, step }) => (
            <tr key={factor_id} className="bg-card">
              <th scope="row" className="max-w-44">
                {factor_labels[factor_id]}
              </th>
              <td className="font-mono">{low}</td>
              <td className="font-mono">{high}</td>
              <td className="font-mono">{step ?? '—'}</td>
            </tr>
          ))}
        </PlannerTable>
        {!sized && (
          <div>
            Run order seed {request.seed} · {request.placement === 'spaced' ? 'Spaced' : 'Random'}{' '}
            center placement
          </div>
        )}
        {sized && response_id && (
          <div className="text-xs">
            Response ID · <span className="font-mono">{response_id}</span>
          </div>
        )}
        <div className="text-xs">
          {sized ? 'Selection' : 'Comparison'} digest ·{' '}
          <span className="font-mono">{record.preview_digest}</span>
        </div>
        {!sized && record.pending_unit_ids.length > 0 && (
          <div>Pending units · {record.pending_unit_ids.join(', ')}</div>
        )}
        {!sized && record.missing_unit_ids.length > 0 && (
          <div>Units with missing results · {record.missing_unit_ids.join(', ')}</div>
        )}
      </details>
    </div>
  );
}

function Entry({ experimentId, record }: { experimentId: string; record: AdoptedDesign }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <li className="min-w-0 space-y-3 p-3 wrap-anywhere">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="font-medium">
            {decisionLabel(record)} · {countLabel(record.added_unit_ids.length, 'planned unit')}
          </h4>
          <div className="text-xs">
            {record.actor} ·{' '}
            <time dateTime={record.created_at}>{formatTimestamp(record.created_at)}</time> ·
            Experiment revision {record.record_revision}
          </div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? 'Hide decision' : 'View decision'}
          <span className="sr-only"> for revision {record.record_revision}</span>
        </Button>
      </div>
      <div className="whitespace-pre-wrap">{record.reason}</div>
      {expanded && <Decision record={record} experimentId={experimentId} />}
    </li>
  );
}

export function PlannerHistory({
  experimentId,
  active,
  initiallyOpen,
  onDenied,
}: {
  experimentId: string;
  active: boolean;
  initiallyOpen: boolean;
  onDenied: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const id = useId();
  const [open, setOpen] = useState(initiallyOpen);
  const [offset, setOffset] = useState(0);
  const query = useQuery({
    queryKey: [...experimentKeys.detail(scopeKey, experimentId), 'design', 'adoptions', offset],
    queryFn: ({ signal }) => designHistory(experimentId, offset, signal),
    enabled: active && open,
    retry: retryUnlessRefused,
    staleTime: 0,
  });
  if (isAccessRefusal(query.error)) return <DesignUnavailable onDenied={onDenied} />;
  const page = query.data;
  return (
    <section aria-labelledby={id} className="@container min-w-0 space-y-3 text-sm">
      <h3 id={id}>
        <Button
          type="button"
          size="sm"
          variant="outline"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Adoption history
        </Button>
      </h3>
      {open &&
        (query.error ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : !page ? (
          <p role="status">Loading adoption history…</p>
        ) : !page.total ? (
          <p role="status">No designs adopted yet.</p>
        ) : (
          <>
            <ol className="divide-y rounded-md border">
              {page.designs.map((record) => (
                <Entry key={record.record_revision} record={record} experimentId={experimentId} />
              ))}
            </ol>
            <TablePagination
              label="Adoption history pages"
              total={page.total}
              limit={page.limit}
              offset={page.offset}
              onOffsetChange={setOffset}
            />
          </>
        ))}
    </section>
  );
}
