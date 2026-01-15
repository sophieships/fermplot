import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { fetchBioprocessGridData } from '@/features/analytics/lib/data';

export async function SummaryMetrics() {
  const bioprocessData = await fetchBioprocessGridData();
  const completedBatches = bioprocessData.filter((batch) => batch.status === 'Completed');
  const inProgressCount = bioprocessData.filter((batch) => batch.status === 'In Progress').length;

  const avgYield =
    completedBatches.length > 0
      ? completedBatches.reduce((sum, batch) => sum + batch.finalProductYield, 0) /
        completedBatches.length
      : 0;
  const avgCellDensity =
    completedBatches.length > 0
      ? completedBatches.reduce((sum, batch) => sum + batch.peakCellDensity, 0) /
        completedBatches.length
      : 0;

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4 mb-8">
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">Total Batches</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">{bioprocessData.length}</div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">Completed</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold text-green-600">{completedBatches.length}</div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">In Progress</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold text-blue-600">{inProgressCount}</div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">Avg Yield</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">{avgYield.toFixed(1)}</div>
          <p className="text-xs text-muted-foreground">g/L</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">
            Avg Cell Density
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">{avgCellDensity.toFixed(1)}</div>
          <p className="text-xs text-muted-foreground">OD600</p>
        </CardContent>
      </Card>
    </div>
  );
}
