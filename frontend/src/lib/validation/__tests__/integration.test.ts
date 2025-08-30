import { describe, it, expect } from 'vitest';
import { fetchBioprocessGridData, fetchBioprocessChartData } from '@/features/analytics/lib/data';

describe('Data Loading Integration', () => {
  describe('fetchBioprocessGridData', () => {
    it('should return validated data', async () => {
      const data = await fetchBioprocessGridData();
      
      expect(data).toBeDefined();
      expect(Array.isArray(data)).toBe(true);
      expect(data.length).toBeGreaterThan(0);
      
      // Check first item structure
      const firstItem = data[0];
      expect(firstItem).toHaveProperty('id');
      expect(firstItem).toHaveProperty('batchId');
      expect(firstItem).toHaveProperty('startTime');
      expect(firstItem).toHaveProperty('status');
      expect(['Completed', 'In Progress', 'Aborted']).toContain(firstItem.status);
    });

    it('should validate all data items', async () => {
      const data = await fetchBioprocessGridData();
      
      data.forEach(item => {
        // Check required fields
        expect(typeof item.id).toBe('string');
        expect(typeof item.batchId).toBe('string');
        expect(typeof item.startTime).toBe('string');
        expect(typeof item.initialSubstrateConcentration).toBe('number');
        expect(typeof item.finalProductYield).toBe('number');
        expect(typeof item.peakCellDensity).toBe('number');
        expect(typeof item.scale).toBe('string');
        
        // Check datetime format
        expect(() => new Date(item.startTime)).not.toThrow();
        if (item.endTime !== '') {
          expect(() => new Date(item.endTime)).not.toThrow();
        }
      });
    });
  });

  describe('fetchBioprocessChartData', () => {
    it('should return the same validated data', async () => {
      const gridData = await fetchBioprocessGridData();
      const chartData = await fetchBioprocessChartData();
      
      expect(chartData).toEqual(gridData);
    });
  });
});