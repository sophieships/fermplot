import { IconChevronDown, IconChevronRight, IconDownload } from '@tabler/icons-react';
import { Fragment, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type {
  AuditAction,
  AuditTargetType,
  ChangeReason,
  WorkspaceAuditLogParams,
} from '@/lib/api/endpoints/workspace-audit-logs';
import { CHANGE_REASONS, formatChangeReason } from '@/lib/change-reason';
import { formatCount } from '@/lib/format-number';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { isWorkspaceAdmin } from '@/lib/workspace-admin';
import { useCurrentUser } from '@/providers/auth-provider';
import { AuditSnapshotRow } from './audit-log-snapshot-row';
import {
  auditLogError,
  useAuditLogExport,
  useWorkspaceAuditLogs,
  WORKSPACE_ADMIN_REQUIRED,
} from './hooks/use-workspace-audit-logs';
import {
  AUDIT_ACTIONS,
  AUDIT_TARGET_TYPES,
  auditActionTone,
  formatAuditAction,
  formatAuditTargetType,
} from './lib/audit-log-labels';

const PAGE_SIZE_OPTIONS = [25, 50, 100, 200] as const;
const DEFAULT_LIMIT = 50;

interface FilterDraft {
  actor: string;
  action: AuditAction | '';
  targetType: AuditTargetType | '';
  targetId: string;
  changeReason: ChangeReason | '';
  fromDate: string;
  toDate: string;
}

const EMPTY_FILTERS: FilterDraft = {
  actor: '',
  action: '',
  targetType: '',
  targetId: '',
  changeReason: '',
  fromDate: '',
  toDate: '',
};

const SELECT_CLASS = 'border-input bg-background h-9 w-full rounded-md border px-3 text-sm';

function toFilterParams(filters: FilterDraft): WorkspaceAuditLogParams {
  const params: WorkspaceAuditLogParams = {};
  const actor = filters.actor.trim();
  if (actor) params.actor = actor;
  if (filters.action) params.action = filters.action;
  if (filters.targetType) params.target_type = filters.targetType;
  const targetId = filters.targetId.trim();
  if (targetId) params.target_id = targetId;
  if (filters.changeReason) params.change_reason = filters.changeReason;
  if (filters.fromDate) params.from_date = `${filters.fromDate}T00:00:00Z`;
  if (filters.toDate) params.to_date = `${filters.toDate}T23:59:59.999Z`;
  return params;
}

function hasAnyFilter(filters: FilterDraft): boolean {
  return Boolean(
    filters.actor.trim() ||
      filters.action ||
      filters.targetType ||
      filters.targetId.trim() ||
      filters.changeReason ||
      filters.fromDate ||
      filters.toDate
  );
}

export function WorkspaceAuditLogView(): React.ReactElement {
  const { principal } = useCurrentUser();
  const isAdmin = isWorkspaceAdmin(principal?.active_workspace?.role);

  const [draft, setDraft] = useState<FilterDraft>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<FilterDraft>(EMPTY_FILTERS);
  const [limit, setLimit] = useState<number>(DEFAULT_LIMIT);
  const [offset, setOffset] = useState<number>(0);
  const [dateError, setDateError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());

  const activeFilters = toFilterParams(applied);
  const queryParams: WorkspaceAuditLogParams = { ...activeFilters, limit, offset };
  const query = useWorkspaceAuditLogs(queryParams, isAdmin);
  const exporter = useAuditLogExport();

  const logs = query.data?.logs ?? [];
  const total = query.data?.total ?? 0;
  const hasMore = query.data?.has_more ?? false;
  const page = Math.floor(offset / limit) + 1;
  const pageCount = Math.max(1, Math.ceil(total / limit));
  const rangeStart = total === 0 || logs.length === 0 ? 0 : offset + 1;
  const rangeEnd = offset + logs.length;

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (draft.fromDate && draft.toDate && draft.fromDate > draft.toDate) {
      setDateError('From date must be on or before to date.');
      return;
    }
    setDateError(null);
    exporter.clearError();
    setApplied({ ...draft });
    setOffset(0);
    setExpandedIds(new Set());
  }

  function clearFilters() {
    setDateError(null);
    exporter.clearError();
    setDraft(EMPTY_FILTERS);
    setApplied(EMPTY_FILTERS);
    setOffset(0);
    setExpandedIds(new Set());
  }

  function toggleRow(id: number) {
    setExpandedIds((current) => {
      const next = new Set(current);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }

  function changeLimit(nextLimit: number) {
    setLimit(nextLimit);
    setOffset(0);
    setExpandedIds(new Set());
  }

  function goToOffset(nextOffset: number) {
    setOffset(nextOffset);
    setExpandedIds(new Set());
  }

  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader
        title="Audit log"
        actions={
          !isAdmin ? null : (
            <Button
              type="button"
              variant="outline"
              disabled={exporter.isExporting}
              onClick={() => void exporter.exportCsv(activeFilters)}
            >
              <IconDownload aria-hidden="true" />
              {exporter.isExporting ? 'Exporting…' : 'Export CSV'}
            </Button>
          )
        }
      />

      {!isAdmin ? (
        <Alert variant="warning">
          <AlertDescription>{WORKSPACE_ADMIN_REQUIRED}</AlertDescription>
        </Alert>
      ) : (
        <>
          <form onSubmit={applyFilters} className="space-y-3 rounded-md border p-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <div className="space-y-1">
                <Label htmlFor="audit-actor">Actor</Label>
                <Input
                  id="audit-actor"
                  value={draft.actor}
                  placeholder="Email or actor ID"
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, actor: event.target.value }))
                  }
                />
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-action">Action</Label>
                <select
                  id="audit-action"
                  className={SELECT_CLASS}
                  value={draft.action}
                  onChange={(event) =>
                    setDraft((current) => ({
                      ...current,
                      action: event.target.value as AuditAction | '',
                    }))
                  }
                >
                  <option value="">All actions</option>
                  {AUDIT_ACTIONS.map((action) => (
                    <option key={action} value={action}>
                      {formatAuditAction(action)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-target-type">Target type</Label>
                <select
                  id="audit-target-type"
                  className={SELECT_CLASS}
                  value={draft.targetType}
                  onChange={(event) =>
                    setDraft((current) => ({
                      ...current,
                      targetType: event.target.value as AuditTargetType | '',
                    }))
                  }
                >
                  <option value="">All target types</option>
                  {AUDIT_TARGET_TYPES.map((targetType) => (
                    <option key={targetType} value={targetType}>
                      {formatAuditTargetType(targetType)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-target-id">Target ID</Label>
                <Input
                  id="audit-target-id"
                  className="font-mono"
                  value={draft.targetId}
                  placeholder="Object ID"
                  onChange={(event) =>
                    setDraft((current) => ({ ...current, targetId: event.target.value }))
                  }
                />
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-change-reason">Change reason</Label>
                <select
                  id="audit-change-reason"
                  className={SELECT_CLASS}
                  value={draft.changeReason}
                  onChange={(event) =>
                    setDraft((current) => ({
                      ...current,
                      changeReason: event.target.value as ChangeReason | '',
                    }))
                  }
                >
                  <option value="">All change reasons</option>
                  {CHANGE_REASONS.map((reason) => (
                    <option key={reason} value={reason}>
                      {formatChangeReason(reason)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-from-date">From date</Label>
                <Input
                  id="audit-from-date"
                  type="date"
                  value={draft.fromDate}
                  onChange={(event) => {
                    setDateError(null);
                    setDraft((current) => ({ ...current, fromDate: event.target.value }));
                  }}
                />
              </div>

              <div className="space-y-1">
                <Label htmlFor="audit-to-date">To date</Label>
                <Input
                  id="audit-to-date"
                  type="date"
                  value={draft.toDate}
                  onChange={(event) => {
                    setDateError(null);
                    setDraft((current) => ({ ...current, toDate: event.target.value }));
                  }}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <Button type="submit" variant="secondary" size="sm">
                  Apply filters
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!hasAnyFilter(draft) && !hasAnyFilter(applied)}
                  onClick={clearFilters}
                >
                  Clear
                </Button>
              </div>

              <div className="flex items-center gap-2">
                <Label htmlFor="audit-limit">Rows per page</Label>
                <select
                  id="audit-limit"
                  className="border-input bg-background h-8 rounded-md border px-2 text-sm"
                  value={String(limit)}
                  onChange={(event) => changeLimit(Number(event.target.value))}
                >
                  {PAGE_SIZE_OPTIONS.map((size) => (
                    <option key={size} value={String(size)}>
                      {size}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </form>

          {dateError && (
            <Alert variant="error">
              <AlertDescription>{dateError}</AlertDescription>
            </Alert>
          )}

          {exporter.error && (
            <Alert variant="error">
              <AlertDescription>{exporter.error}</AlertDescription>
            </Alert>
          )}

          {query.error && (
            <LoadError
              error={auditLogError(query.error, '') || query.error}
              onRetry={() => void query.refetch()}
            />
          )}

          {query.isPending ? (
            <p role="status" className="text-muted-foreground text-sm">
              Loading audit log…
            </p>
          ) : query.error && logs.length === 0 ? null : logs.length === 0 ? (
            <p role="status" className="text-muted-foreground text-sm">
              No audit events match the active filters.
            </p>
          ) : (
            <>
              <Table variant="bordered">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10" />
                    <TableHead>Time</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Target</TableHead>
                    <TableHead>Reason</TableHead>
                    <TableHead>Request ID</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {logs.map((entry) => {
                    const expanded = expandedIds.has(entry.id);
                    const detailId = `audit-entry-detail-${entry.id}`;
                    return (
                      <Fragment key={entry.id}>
                        <TableRow>
                          <TableCell>
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              aria-expanded={expanded}
                              aria-controls={detailId}
                              aria-label={`${expanded ? 'Collapse' : 'Expand'} snapshot for event ${entry.id}`}
                              onClick={() => toggleRow(entry.id)}
                            >
                              {expanded ? (
                                <IconChevronDown aria-hidden="true" />
                              ) : (
                                <IconChevronRight aria-hidden="true" />
                              )}
                            </Button>
                          </TableCell>
                          <TableCell size="sm" className="tabular-nums">
                            <span title={timestampTitle(entry.event_time)}>
                              {formatTimestamp(entry.event_time, entry.event_time)}
                            </span>
                          </TableCell>
                          <TableCell className="font-medium">{entry.actor}</TableCell>
                          <TableCell>
                            <Badge variant="status" tone={auditActionTone(entry.action)}>
                              {formatAuditAction(entry.action)}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <span>{formatAuditTargetType(entry.target_type)}</span>
                            {entry.target_id && (
                              <span className="text-muted-foreground block font-mono text-xs">
                                {entry.target_id}
                              </span>
                            )}
                          </TableCell>
                          <TableCell>
                            {entry.change_reason ? (
                              <div className="space-y-0.5">
                                <Badge
                                  variant="status"
                                  tone="neutral"
                                  title={entry.change_reason_note ?? undefined}
                                >
                                  {formatChangeReason(entry.change_reason)}
                                </Badge>
                                {entry.change_reason_note && (
                                  <span
                                    className="text-muted-foreground block max-w-xs truncate text-xs"
                                    title={entry.change_reason_note}
                                  >
                                    {entry.change_reason_note}
                                  </span>
                                )}
                              </div>
                            ) : (
                              <span className="text-muted-foreground">—</span>
                            )}
                          </TableCell>
                          <TableCell size="sm" className="font-mono">
                            {entry.request_id ?? '—'}
                          </TableCell>
                        </TableRow>
                        {expanded && <AuditSnapshotRow entry={entry} detailId={detailId} />}
                      </Fragment>
                    );
                  })}
                </TableBody>
              </Table>

              <div className="flex w-full min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
                <p className="text-muted-foreground text-xs">
                  Showing{' '}
                  <span className="font-mono tabular-nums">
                    {rangeStart}–{rangeEnd}
                  </span>{' '}
                  of <span className="font-mono tabular-nums">{formatCount(total)}</span> events
                </p>
                <span className="hidden flex-1 sm:block" />
                <nav
                  aria-label="Audit log pages"
                  className="flex w-full shrink-0 items-center gap-2.5 sm:w-auto"
                >
                  <p className="text-muted-foreground mr-auto text-xs whitespace-nowrap">
                    Page <span className="font-mono tabular-nums">{page}</span> of{' '}
                    <span className="font-mono tabular-nums">{pageCount}</span>
                  </p>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={offset === 0 || query.isFetching}
                    onClick={() => goToOffset(Math.max(0, offset - limit))}
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!hasMore || query.isFetching}
                    onClick={() => goToOffset(offset + limit)}
                  >
                    Next
                  </Button>
                </nav>
              </div>
            </>
          )}
        </>
      )}
    </PageContainer>
  );
}
