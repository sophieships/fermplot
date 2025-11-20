"use client"

import ReactECharts from 'echarts-for-react';
import { useTheme } from "next-themes"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"

export function UsageChart() {
  const { theme } = useTheme()
  
  const option = {
    tooltip: {
      trigger: 'axis'
    },
    grid: {
      left: '3%',
      right: '4%',
      bottom: '3%',
      containLabel: true
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
      axisLine: {
        lineStyle: {
          color: theme === 'dark' ? '#ccc' : '#333'
        }
      }
    },
    yAxis: {
      type: 'value',
      axisLine: {
        lineStyle: {
          color: theme === 'dark' ? '#ccc' : '#333'
        }
      },
      splitLine: {
        lineStyle: {
          color: theme === 'dark' ? '#333' : '#eee'
        }
      }
    },
    series: [
      {
        name: 'Runs',
        type: 'line',
        stack: 'Total',
        smooth: true,
        data: [3, 5, 2, 8, 6, 4, 7],
        itemStyle: {
          color: '#3b82f6'
        },
        areaStyle: {
          color: '#3b82f6',
          opacity: 0.2
        }
      },
      {
        name: 'Uploads',
        type: 'line',
        stack: 'Total',
        smooth: true,
        data: [5, 8, 6, 12, 9, 7, 10],
        itemStyle: {
          color: '#10b981'
        },
        areaStyle: {
          color: '#10b981',
          opacity: 0.2
        }
      }
    ]
  };

  return (
    <Card className="col-span-full lg:col-span-4">
      <CardHeader>
        <CardTitle>System Usage</CardTitle>
        <CardDescription>
          Weekly runs and data uploads
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ReactECharts option={option} style={{ height: '350px', width: '100%' }} />
      </CardContent>
    </Card>
  )
}

