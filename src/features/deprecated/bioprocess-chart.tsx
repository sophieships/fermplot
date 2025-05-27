'use client';

import { ResponsiveBar } from '@nivo/bar';
import { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';

interface BioprocessChartProps {
  data: BioprocessRow[];
}

// Define a type for the Nivo data, which might be a subset or transformed version of BioprocessRow
type NivoBarData = {
  batchId: string;
  initialSubstrateConcentration: number;
  finalProductYield: number;
  peakCellDensity: number;
  // [key: string]: string | number; // Allow other properties if needed for Nivo
};


export function BioprocessChart({ data }: BioprocessChartProps) {
  const chartData: NivoBarData[] = data.map(item => ({
    batchId: item.batchId,
    initialSubstrateConcentration: item.initialSubstrateConcentration,
    finalProductYield: item.finalProductYield,
    peakCellDensity: item.peakCellDensity,
  }));

  return (
    <div style={{ height: '400px' }}> {/* Ensure the parent container has a defined height */}
      <ResponsiveBar
        data={chartData}
        keys={['initialSubstrateConcentration', 'finalProductYield', 'peakCellDensity']}
        indexBy="batchId"
        groupMode="grouped"
        margin={{ top: 50, right: 170, bottom: 60, left: 60 }}
        padding={0.3}
        valueScale={{ type: 'linear' }}
        indexScale={{ type: 'band', round: true }}
        colors={{ scheme: 'nivo' }}
        defs={[
            {
                id: 'dots',
                type: 'patternDots',
                background: 'inherit',
                color: '#38bcb2',
                size: 4,
                padding: 1,
                stagger: true
            },
            {
                id: 'lines',
                type: 'patternLines',
                background: 'inherit',
                color: '#eed312',
                rotation: -45,
                lineWidth: 6,
                spacing: 10
            }
        ]}
        borderColor={{
            from: 'color',
            modifiers: [['darker', 1.6]]
        }}
        axisTop={null}
        axisRight={null}
        axisBottom={{
            tickSize: 5,
            tickPadding: 5,
            tickRotation: 0,
            legend: 'Batch ID',
            legendPosition: 'middle',
            legendOffset: 32,
            truncateTickAt: 0
        }}
        axisLeft={{
            tickSize: 5,
            tickPadding: 5,
            tickRotation: 0,
            legend: 'Value',
            legendPosition: 'middle',
            legendOffset: -40,
            truncateTickAt: 0
        }}
        labelSkipWidth={12}
        labelSkipHeight={12}
        labelTextColor={{
            from: 'color',
            modifiers: [['darker', 1.6]]
        }}
        legends={[
            {
                dataFrom: 'keys',
                anchor: 'bottom-right',
                direction: 'column',
                justify: false,
                translateX: 120,
                translateY: 0,
                itemsSpacing: 2,
                itemWidth: 100,
                itemHeight: 20,
                itemDirection: 'left-to-right',
                itemOpacity: 0.85,
                symbolSize: 20,
                effects: [
                    {
                        on: 'hover',
                        style: {
                            itemOpacity: 1
                        }
                    }
                ]
            }
        ]}
        role="application"
        ariaLabel="Nivo bar chart showing bioprocess data"
        barAriaLabel={e=>e.id+": "+e.formattedValue+" in batch: "+e.indexValue}
      />
    </div>
  );
} 