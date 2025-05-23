import { BioprocessGrid } from "@/components/bioprocess-grid";
import { BioprocessPlotlyChartWrapper } from "@/components/bioprocess-plotly-chart-wrapper";
import { bioprocessData } from "@/app/bioprocess-data";

export default function DashboardPage() {
    return (
      <div className="container mx-auto py-4">
        <h1 className="text-2xl font-bold mb-4">Bioprocess Overview</h1>
        
        <div className="mb-8">
          <h2 className="text-xl font-semibold mb-2">Process Data Grid</h2>
          <BioprocessGrid rowData={bioprocessData} />
        </div>
        
        <div>
          <h2 className="text-xl font-semibold mb-2">Batch Comparison Chart</h2>
          <BioprocessPlotlyChartWrapper data={bioprocessData} />
        </div>
      </div>
    )
}