"use client"

import Plot from "react-plotly.js"
import "plotly.js-dist-min"
import { Data } from "plotly.js"

interface PlotlyChartProps {
  data: {
    category: string
    value1: number
    value2: number
    text1: string
    text2: string
  }[]
}

export function PlotlyChart({ data }: PlotlyChartProps) {
  const categories = data.map((d) => d.category)
  const values1 = data.map((d) => d.value1)
  const values2 = data.map((d) => d.value2)
  const texts1 = data.map((d) => d.text1)
  const texts2 = data.map((d) => d.text2)

  const trace1: Data = {
    x: categories,
    y: values1,
    text: texts1,
    name: "Value 1",
    type: "bar",
    hoverinfo: "text",
  }

  const trace2: Data = {
    x: categories,
    y: values2,
    text: texts2,
    name: "Value 2",
    type: "bar",
    hoverinfo: "text",
  }

  return (
    <Plot
      data={[trace1, trace2]}
      layout={{
        title: { text: "Plotly Grouped Bar Chart" },
        barmode: "group",
        autosize: true,
      }}
      useResizeHandler
      className="h-full w-full"
    />
  )
} 