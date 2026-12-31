import type { EChartsInstance } from 'echarts-for-react';
import { createContext, type ReactNode, useContext, useLayoutEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { logError } from '@/lib/error-utils';
import { humanizeCode } from '@/lib/status';
import type { ScientificProvenance } from './chart-export-provenance';
import { FLAGGED_MARKER_SERIES_ID } from './flagged-markers';

export interface FigurePanel {
  title: string;
  notes?: readonly string[];
  option: object;
  provenance?: ScientificProvenance;
  legend?: readonly { label: string; color: string; symbol?: string }[];
}
export interface FigureSource {
  name: string;
  panels: FigurePanel[];
}
export interface PanelContext {
  notes?: readonly string[];
  exclusions?: readonly {
    variable_name: string | null;
    count: number;
    quality?: string;
    ineligibility_reason?: string;
  }[];
  name: string;
  provenance?: ScientificProvenance;
}

export function excludedNotes(exclusions: PanelContext['exclusions'], metric: string) {
  return (
    exclusions
      ?.filter((entry) => entry.variable_name === metric)
      .map(
        (entry) =>
          `${entry.count} excluded · ${humanizeCode(entry.quality ?? entry.ineligibility_reason ?? 'unknown')}`
      ) ?? []
  );
}

export function visibleOption(option: object, instance: EChartsInstance | null) {
  const live = instance?.getOption();
  if (!live) return option;
  const selected = (live.legend as { selected?: Record<string, boolean> }[] | undefined)?.[0]
    ?.selected;
  const series = (option as { series: { id?: string; name?: string }[] }).series;
  return {
    ...option,
    dataZoom: live.dataZoom,
    series: selected
      ? series.filter(({ id, name }) => {
          if (!name) return true;
          const owner = id?.startsWith(FLAGGED_MARKER_SERIES_ID)
            ? name.slice(0, name.lastIndexOf(' ('))
            : name;
          return selected[owner] !== false;
        })
      : series,
  };
}

type ReadFigure = () => FigureSource;
const Grid = createContext<Map<number, ReadFigure> | null>(null);

export function useGridFigure(index: number, read: ReadFigure) {
  const grid = useContext(Grid);
  useLayoutEffect(() => {
    if (!grid) return;
    grid.set(index, read);
    return () => {
      grid.delete(index);
    };
  }, [grid, index, read]);
}

export function FigureGrid({
  children,
  count,
  name,
}: {
  children: ReactNode;
  count: number;
  name: string;
}) {
  const [panels] = useState(() => new Map<number, ReadFigure>());
  return (
    <Grid.Provider value={panels}>
      {count > 1 && (
        <div className="mb-2 flex justify-end">
          <FigureButton
            label="Export grid"
            read={() => {
              if (panels.size !== count) throw new Error('Some panels are unavailable.');
              return {
                name,
                panels: Array.from({ length: count }, (_, i) => panels.get(i)!().panels[0]),
              };
            }}
          />
        </div>
      )}
      {children}
    </Grid.Provider>
  );
}

export function FigureButton({
  read,
  label = 'Export figure',
}: {
  read: ReadFigure;
  label?: string;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="secondary">
          {label}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <FigureItems read={read} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function FigureItems({ read }: { read: ReadFigure }) {
  const [width, setWidth] = useState('180');
  const [dpi, setDpi] = useState('300');
  async function save(format: 'svg' | 'png' | 'copy' | 'zip') {
    try {
      const source = read();
      const result = import('./export-run-chart').then(({ exportFigure }) =>
        exportFigure(source, Number(width), Number(dpi), format)
      );
      if (format === 'copy') {
        await navigator.clipboard.write([new ClipboardItem({ 'image/png': result })]);
        toast.success('Image copied.');
      } else await result;
    } catch (error) {
      logError(error, { operation: 'exportFigure' });
      toast.error(
        error instanceof RangeError
          ? 'Image too large. Try a smaller width or resolution.'
          : format === 'copy'
            ? 'Could not copy the image. Download PNG instead.'
            : 'Could not export the figure. Check that all panels loaded or try a smaller width or resolution.'
      );
    }
  }
  return (
    <>
      <DropdownMenuItem onSelect={() => void save('png')}>Export PNG</DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void save('svg')}>Export SVG</DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void save('zip')}>Images and data (ZIP)</DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void save('copy')}>Copy image</DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuLabel>Width</DropdownMenuLabel>
      <DropdownMenuRadioGroup value={width} onValueChange={setWidth}>
        {[
          ['85', 'One column · 85 mm'],
          ['180', 'Two columns · 180 mm'],
          ['305', 'Slide · 305 mm'],
        ].map(([value, label]) => (
          <DropdownMenuRadioItem
            key={value}
            value={value}
            onSelect={(event) => event.preventDefault()}
          >
            {label}
          </DropdownMenuRadioItem>
        ))}
      </DropdownMenuRadioGroup>
      <DropdownMenuLabel>PNG resolution</DropdownMenuLabel>
      <DropdownMenuRadioGroup className="flex" value={dpi} onValueChange={setDpi}>
        {['150', '300', '600'].map((value) => (
          <DropdownMenuRadioItem
            key={value}
            value={value}
            onSelect={(event) => event.preventDefault()}
          >
            {value} dpi
          </DropdownMenuRadioItem>
        ))}
      </DropdownMenuRadioGroup>
      <DropdownMenuSeparator />
    </>
  );
}
