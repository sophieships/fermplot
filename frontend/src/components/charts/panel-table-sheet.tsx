'use client';

import { type RowData, type TableOptions, tableFeatures, useTable } from '@tanstack/react-table';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';

/** Row cap, stated in the sheet; the CSV export has the rest. */
export const MAX_TABLE_ROWS = 500;

export const panelTableFeatures = tableFeatures({});

interface PanelTableSheetProps<TRow extends RowData> {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  testId: string;
  title: React.ReactNode;
  description: string;
  columns: TableOptions<typeof panelTableFeatures, TRow>['columns'];
  data: TRow[];
}

export function PanelTableSheet<TRow extends RowData>({
  open,
  onOpenChange,
  testId,
  title,
  description,
  columns,
  data,
}: PanelTableSheetProps<TRow>) {
  const table = useTable({ features: panelTableFeatures, columns, data });

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        variant="flush"
        className="data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
        data-testid={testId}
      >
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          <SheetDescription>{description}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
          <table className="w-full border-collapse text-sm">
            <thead>
              {table.getHeaderGroups().map((headerGroup) => (
                <tr key={headerGroup.id}>
                  {headerGroup.headers.map((header) => (
                    <th
                      key={header.id}
                      scope="col"
                      className="sticky top-0 bg-background py-1.5 pr-3 text-left font-medium shadow-hairline-bottom"
                    >
                      <table.FlexRender header={header} />
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id} className="border-b last:border-b-0">
                  {row.getAllCells().map((cell) => (
                    <td
                      key={cell.id}
                      className="py-1 pr-3 font-mono text-mono tabular-nums first:w-20"
                    >
                      <table.FlexRender cell={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SheetContent>
    </Sheet>
  );
}
