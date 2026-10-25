/** The receipt a workspace command answers, for mocked API modules and fetch responses. */
export function commandReceipt<Operation extends string, Kind extends string>(
  operation: Operation,
  kind: Kind,
  id: string,
  dataRevision = '1'
) {
  return {
    receipt_id: '99999999-9999-4999-8999-999999999999',
    operation,
    idempotency_key: 'key',
    status_code: 201,
    committed_at: '2026-06-01T00:00:00Z',
    result: { kind, id, data_revision: dataRevision },
  };
}
