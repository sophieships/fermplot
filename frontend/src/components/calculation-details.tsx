import { useState } from 'react';
import type { components } from '@/lib/api/generated/openapi';
import { humanizeCode } from '@/lib/status';

export function CalculationDetails({
  evidence,
}: {
  evidence?: components['schemas']['CalculationEvidence'] | null;
}) {
  const [open, setOpen] = useState(false);
  if (!evidence) return null;
  return (
    <div>
      <strong>Calculated</strong> · {evidence.formula}
      <details onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary className="cursor-pointer">Inputs and exclusions</summary>
        {open && (
          <div className="max-h-64 overflow-auto">
            {[evidence.left, evidence.right, evidence.series ?? []].map(
              (rows, i) =>
                rows.length > 0 && (
                  <table
                    key={['first', 'second', 'calculated'][i]}
                    className="w-full text-left text-xs"
                  >
                    <caption>{['First input', 'Second input', 'Calculated readings'][i]}</caption>
                    <thead>
                      <tr>
                        <th>Hours</th>
                        <th>UTC</th>
                        <th>Sample</th>
                        <th>Reading</th>
                        <th>Excluded</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row, j) => (
                        <tr key={`${row.sample}-${row.hours}-${j}`}>
                          <td>{row.hours ?? '—'}</td>
                          <td>{row.instant ?? '—'}</td>
                          <td>{row.sample ?? '—'}</td>
                          <td>{row.value ?? '—'}</td>
                          <td>{row.reason ? humanizeCode(row.reason) : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
            )}
          </div>
        )}
        {evidence.omitted > 0 && (
          <div>
            Showing {evidence.left.length + evidence.right.length + (evidence.series?.length ?? 0)}{' '}
            of{' '}
            {evidence.left.length +
              evidence.right.length +
              (evidence.series?.length ?? 0) +
              evidence.omitted}{' '}
            input and calculated rows
          </div>
        )}
      </details>
    </div>
  );
}
