import { z } from 'zod';
import bioprocessDataJson from '@/app/(dashboard)/analytics/demo-data/bioprocess-data.json';
import type { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';
import { BioprocessDemoDataSchema } from '@/lib/validation/demo-data.schema';

function fetchBioprocessData(): BioprocessRow[] {
  try {
    const validatedData = BioprocessDemoDataSchema.parse(bioprocessDataJson);
    return validatedData as BioprocessRow[];
  } catch (error) {
    if (error instanceof z.ZodError) {
      console.error('Invalid bioprocess data format:', error.errors);
      throw new Error('Invalid bioprocess data format');
    }
    throw error;
  }
}

export async function fetchBioprocessGridData(): Promise<BioprocessRow[]> {
  return fetchBioprocessData();
}

export async function fetchBioprocessChartData(): Promise<BioprocessRow[]> {
  return fetchBioprocessData();
}
