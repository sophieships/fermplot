import { formatFieldValue, isFieldRecord } from '@/lib/format-field';
import { humanizeCode } from '@/lib/status';

function isNested(value: unknown): boolean {
  return (
    isFieldRecord(value) ||
    (Array.isArray(value) && value.some((entry) => typeof entry === 'object' && entry !== null))
  );
}

/** An untyped JSON value as labelled rows, nested objects indented under their label. */
export function FieldList({ value }: { value: unknown }) {
  if (Array.isArray(value) && isNested(value))
    return (
      <ol className="min-w-0 space-y-2">
        {value.map((entry, index) => (
          <li key={index} className="min-w-0 border-l pl-3">
            <FieldList value={entry} />
          </li>
        ))}
      </ol>
    );
  if (!isFieldRecord(value) || Object.keys(value).length === 0)
    return <p className="min-w-0 text-sm [overflow-wrap:anywhere]">{formatFieldValue(value)}</p>;
  return (
    <dl className="min-w-0 space-y-1.5 text-sm">
      {Object.entries(value).map(([key, entry]) => (
        <div key={key} className="min-w-0">
          <dt className="text-muted-foreground text-xs">{humanizeCode(key)}</dt>
          <dd className="min-w-0 [overflow-wrap:anywhere]">
            {isNested(entry) ? (
              <div className="mt-1 border-l pl-3">
                <FieldList value={entry} />
              </div>
            ) : (
              formatFieldValue(entry)
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
