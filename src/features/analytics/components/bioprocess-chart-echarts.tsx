"use client";
import ReactEChartsCore from 'echarts-for-react/lib/core';
import * as echarts from 'echarts/core';
import {
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
} from 'echarts/components';
import { BarChart } from 'echarts/charts';
import { CanvasRenderer } from 'echarts/renderers';
import { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';

echarts.use([
  ToolboxComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  BarChart,
  CanvasRenderer
]);

interface BioprocessChartEchartsProps {
  data: BioprocessRow[];
}

export function Chart({ data }: BioprocessChartEchartsProps) {
    const labelOption = {
        show: true,
        position: 'top',
        fontSize: 12,
        formatter: '{c}',
    };

    // Prepare data for each metric
    const batchIds = data.map(row => row.batchId);
    const initialSubstrate = data.map(row => row.initialSubstrateConcentration);
    const finalYield = data.map(row => row.finalProductYield);
    const peakDensity = data.map(row => row.peakCellDensity);

    const option = {
        tooltip: {
            trigger: 'axis',
            axisPointer: {
                type: 'shadow',
            },
        },
        legend: {
            data: ['Initial Substrate (g/L)', 'Final Yield (g/L)', 'Peak Cell Density (OD600)'],
            top: 10,
        },
        toolbox: {
            show: true,
            orient: 'vertical',
            left: 'right',
            top: 'center',
            feature: {
                mark: { show: true },
                dataView: { show: true, readOnly: false },
                magicType: { show: true, type: ['line', 'bar', 'stack'] },
                restore: { show: true },
                saveAsImage: { show: true },
            },
        },
        grid: {
            left: '3%',
            right: '4%',
            bottom: '8%',
            containLabel: true,
        },
        xAxis: [
            {
                type: 'category',
                axisTick: { show: false },
                data: batchIds,
                name: 'Batch ID',
                nameLocation: 'middle',
                nameGap: 30,
            },
        ],
        yAxis: [
            {
                type: 'value',
                name: 'Value',
            },
        ],
        series: [
            {
                name: 'Initial Substrate (g/L)',
                type: 'bar',
                label: labelOption,
                emphasis: { focus: 'series' },
                data: initialSubstrate,
                itemStyle: { color: '#5470C6' },
            },
            {
                name: 'Final Yield (g/L)',
                type: 'bar',
                label: labelOption,
                emphasis: { focus: 'series' },
                data: finalYield,
                itemStyle: { color: '#91CC75' },
            },
            {
                name: 'Peak Cell Density (OD600)',
                type: 'bar',
                label: labelOption,
                emphasis: { focus: 'series' },
                data: peakDensity,
                itemStyle: { color: '#FAC858' },
            },
        ],
    };

    return (
        <div style={{ width: '100%', height: 400 }}>
            <ReactEChartsCore
                echarts={echarts}
                option={option}
                notMerge={true}
                lazyUpdate={true}
                theme={"theme_name"}
                style={{ height: 400 }}
            />
        </div>
    );
}