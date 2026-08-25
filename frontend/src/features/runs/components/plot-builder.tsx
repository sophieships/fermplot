'use client';

import { useTheme } from 'next-themes';
import {
  drawnAxes,
  MAX_AXES,
  NO_UNIT_KEY,
  seriesColorFor,
} from '@/components/charts/run-time-series-layout';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet';
import { useIsMobile } from '@/hooks/use-mobile';
import type { AxisId, PlotLayout, PlotLayoutAxis } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

interface PlotBuilderProps {
  /** The run's variables, in the order the chart colours them. */
  variables: readonly RunDataVariable[];
  layout: PlotLayout;
  onToggleVariable: (variableName: string) => void;
  onSetAxis: (variableName: string, axisId: AxisId) => void;
  onReset: () => void;
  isCustom: boolean;
}

/**
 * The axes a variable can be moved to: the ones the layout holds plus the next
 * one while there is room. Offering all four regardless would let a user pick
 * an axis that neither exists nor is the one about to be opened.
 */
function axisOptions(axisCount: number): AxisId[] {
  const count = Math.min(axisCount + 1, MAX_AXES);
  return Array.from({ length: count }, (_, index) => (index + 1) as AxisId);
}

export function PlotBuilder({
  variables,
  layout,
  onToggleVariable,
  onSetAxis,
  onReset,
  isCustom,
}: PlotBuilderProps) {
  const { resolvedTheme } = useTheme();
  const isMobile = useIsMobile();
  const isDark = resolvedTheme === 'dark';
  const hidden = new Set(layout.hidden);
  const displayNames = new Map(
    variables.map((variable) => [variable.variable_name, variable.variable_display_name])
  );
  const colors = new Map(
    variables.map((variable, index) => [variable.variable_name, seriesColorFor(index, isDark)])
  );
  const options = axisOptions(layout.axes.length);

  // With more than one axis drawn the chart takes each axis line's colour from
  // the first variable still drawn on it, so the swatch reads the same list;
  // with one the line stays neutral and the swatch is only a series key.
  const swatchFor = (axis: PlotLayoutAxis) =>
    colors.get(axis.variables.find((name) => !hidden.has(name)) ?? axis.variables[0]);

  if (variables.length === 0) return null;

  // The axis count is the chart's own: `drawnAxes` resolves `hidden` away and
  // drops an axis left empty -- except when nothing is left at all, where it
  // keeps the stored axes rather than hand ECharts none, so hiding every
  // variable reads as "0 shown" against the axes still drawn. The shown count is
  // counted off the variables, which is the list the checkboxes act on.
  const shownCount = variables.filter((variable) => !hidden.has(variable.variable_name)).length;
  const axisCount = drawnAxes(layout).length;
  const summary = `${shownCount} shown · ${axisCount} ${axisCount === 1 ? 'axis' : 'axes'}`;

  const resetButton = (
    <Button variant="outline" size="sm" onClick={onReset} disabled={!isCustom}>
      Reset to auto
    </Button>
  );

  const axisList = (
    <div className="space-y-3">
      {layout.axes.map((axis) => (
        <div key={axis.id} data-testid={`plot-axis-${axis.id}`}>
          <div className="mb-1 flex items-center gap-2">
            <span
              aria-hidden="true"
              data-testid={`plot-axis-swatch-${axis.id}`}
              className="size-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: swatchFor(axis) }}
            />
            <span className="text-xs font-medium">
              {`Y${axis.id}`}
              <span className="ml-1 text-muted-foreground">{axis.unit ?? NO_UNIT_KEY}</span>
            </span>
            {axis.mixed && (
              <Badge variant="outline" className="border-warning/30 bg-warning-bg text-warning">
                mixed units
              </Badge>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {axis.variables.map((name) => {
              const label = displayNames.get(name) ?? name;
              const isVisible = !hidden.has(name);
              return (
                <div
                  key={name}
                  className="flex items-center gap-2 rounded-md border px-2 py-1"
                  data-testid={`plot-variable-${name}`}
                >
                  <Checkbox
                    id={`plot-variable-checkbox-${name}`}
                    checked={isVisible}
                    onCheckedChange={() => onToggleVariable(name)}
                  />
                  <Label
                    htmlFor={`plot-variable-checkbox-${name}`}
                    className="cursor-pointer text-sm font-normal"
                  >
                    {label}
                  </Label>
                  {/* A hidden variable is not on the plot, so there is no axis
                      to move it to until it is shown again. */}
                  {isVisible && (
                    <Select
                      value={String(axis.id)}
                      onValueChange={(value) => onSetAxis(name, Number(value) as AxisId)}
                    >
                      <SelectTrigger
                        size="sm"
                        aria-label={`Axis for ${label}`}
                        className="h-7 px-2"
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {options.map((id) => (
                          <SelectItem key={id} value={String(id)}>
                            {`Y${id}`}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );

  // A chip per variable plus its axis select needs more than a 390px column has,
  // and the chart underneath is what the column is for. The same controls move
  // into a sheet, leaving a button and the one line that says what is plotted.
  if (isMobile) {
    return (
      <section
        aria-label="Plot builder"
        className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border p-3"
      >
        <Sheet>
          <SheetTrigger asChild>
            <Button variant="outline" size="sm" data-testid="plot-builder-sheet-trigger">
              Variables &amp; axes
            </Button>
          </SheetTrigger>
          <SheetContent side="bottom" className="max-h-[85svh]">
            <SheetHeader>
              <SheetTitle>Variables &amp; axes</SheetTitle>
              <SheetDescription>{summary}</SheetDescription>
            </SheetHeader>
            {/* The scroll is the list's, not the sheet's: `SheetContent` holds its
                close button `absolute top-4 right-4` inside itself, so scrolling
                the whole sheet takes the title and the way out with it, and a
                run with four axes of chips scrolls plenty. */}
            <div className="space-y-3 overflow-y-auto px-4 pb-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-medium">Plotted variables</h3>
                {resetButton}
              </div>
              {axisList}
            </div>
          </SheetContent>
        </Sheet>
        <span className="text-xs text-muted-foreground" data-testid="plot-builder-summary">
          {summary}
        </span>
      </section>
    );
  }

  return (
    <section aria-label="Plot builder" className="rounded-md border p-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium">Plotted variables</h3>
        <div className="flex items-center gap-2">
          {layout.hidden.length > 0 && (
            <span className="text-xs text-muted-foreground">{layout.hidden.length} hidden</span>
          )}
          {resetButton}
        </div>
      </div>
      {axisList}
    </section>
  );
}
