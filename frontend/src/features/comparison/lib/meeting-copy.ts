import { formulaSafe } from '@/lib/csv-safety';
import { logError } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import type { MeetingSheet } from './compare-summary';

export async function copyMeeting(sheet: MeetingSheet) {
  const table = document.createElement('table');
  const plain = [sheet.headers, ...sheet.rows]
    .map((row, index) => {
      const tr = table.insertRow();
      return row
        .map((value) => {
          const text = formulaSafe(String(value ?? '').replace(/[\r\n\t]/g, ' '));
          const cell = document.createElement(index === 0 ? 'th' : 'td');
          cell.textContent = text;
          tr.append(cell);
          return text;
        })
        .join('\t');
    })
    .join('\r\n');
  try {
    if (typeof ClipboardItem !== 'undefined' && navigator.clipboard.write) {
      await navigator.clipboard.write([
        new ClipboardItem({
          'text/html': new Blob([table.outerHTML], { type: 'text/html' }),
          'text/plain': new Blob([plain], { type: 'text/plain' }),
        }),
      ]);
    } else await navigator.clipboard.writeText(plain);
    toast.success('Selected rows copied');
  } catch (error) {
    logError(error, { action: 'copyMeeting' });
    toast.error('Could not copy. Allow clipboard access and try again.');
  }
}
