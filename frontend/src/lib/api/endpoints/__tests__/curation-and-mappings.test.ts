// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ValidationError } from '../../errors';
import { curationAPI } from '../curation';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});
const point = {
  data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  column_name: 'OD 600 (AU)',
  row_index: 3,
};

describe('curation and metric mapping API clients', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('rejects invalid edit-value requests before sending', async () => {
    expect(() =>
      curationAPI.editValue(
        {
          point,
          measurement_type_id: '99999999-9999-9999-9999-999999999991',
          unit: 'AU',
          reason: 'Bad payload',
          value_numeric: Number.NaN,
          change_reason: 'correction',
        },
        'ui-edit-key'
      )
    ).toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });
});
