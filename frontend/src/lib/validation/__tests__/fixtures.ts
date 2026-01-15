export const VALID_DATETIME = '2023-01-01T00:00:00Z';
export const VALID_DATETIME_END = '2023-12-31T23:59:59Z';
export const VALID_UUID = '123e4567-e89b-12d3-a456-426614174000';
export const VALID_BATCH_ID = 'BATCH-2023-001';

export const validMetadata = {
  organism: 'E. coli',
  productName: 'Insulin',
  targetProduct: 'Human Insulin',
  mediaType: 'LB Medium',
  temperature: 37,
  pH: 7.2,
  dissolvedOxygen: 40,
};

export const validBioprocessBatch = {
  id: VALID_BATCH_ID,
  name: 'Test Batch',
  bioreactorType: 'stirred-tank' as const,
  phase: 'production' as const,
  startDate: VALID_DATETIME,
  metadata: validMetadata,
  measurements: [],
  createdAt: VALID_DATETIME,
  updatedAt: VALID_DATETIME,
};

export const validBioprocessRow = {
  id: VALID_BATCH_ID,
  name: 'Test Batch',
  phase: 'production' as const,
  startDate: VALID_DATETIME,
  duration: '4 days',
  yield: 85.5,
  temperature: 37,
  pH: 7.2,
  dissolvedOxygen: 40,
  viability: 95,
  status: 'active' as const,
};

export const validDemoRow = {
  id: 'bp001',
  batchId: 'F2023-001',
  startTime: '2023-01-10T08:00:00Z',
  endTime: '2023-01-15T16:30:00Z',
  initialSubstrateConcentration: 20.5,
  finalProductYield: 5.2,
  peakCellDensity: 65.3,
  status: 'Completed' as const,
  scale: 'Lab (5L)',
};
