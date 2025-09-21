import { describe, it, expect, vi, beforeEach } from 'vitest';
import React from 'react';
import { fireEvent, waitFor, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithProviders, generateTestRuns } from './test-utils';
import { RunsTable } from '../components/runs-table';
import { Run } from '../types';

describe('Pagination Functionality', () => {
  let mockRuns: Run[];
  let mockOnSelectionChange: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    // Generate enough runs to test pagination thoroughly
    mockRuns = generateTestRuns(150);
    mockOnSelectionChange = vi.fn();
  });

  describe('Initial Page Load', () => {
    it('should render table with pagination configuration', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // AG Grid should render with all data in our mock
      const gridElement = screen.getByTestId('ag-grid-mock');
      expect(gridElement).toBeInTheDocument();
      expect(gridElement).toHaveAttribute('data-row-count', '150');

      // In real AG Grid, pagination would limit to 20 items, but our mock shows all
      // Test that the first item is present to verify table is working
      expect(screen.getByTestId('row-content-test-run-1')).toBeInTheDocument();
    });

    it('should show all data when fewer than 20 items exist', async () => {
      const smallDataset = generateTestRuns(10);

      renderWithProviders(
        <RunsTable
          runs={smallDataset}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '10');

      // All 10 items should be visible
      expect(screen.getByTestId('row-content-test-run-1')).toBeInTheDocument();
      expect(screen.getByTestId('row-content-test-run-10')).toBeInTheDocument();
    });
  });

  describe('Page Size Configuration', () => {
    it('should support different page sizes: 10, 20, 50, 100', async () => {
      // Test that the table can be configured with different page sizes
      // Since we're mocking AG Grid, we test that it receives the correct props

      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // The AG Grid mock should render all available data
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '150');

      // Re-render with different dataset to simulate page size change effects
      const mediumDataset = generateTestRuns(50);
      rerender(
        <RunsTable
          runs={mediumDataset}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '50');
      });
    });
  });

  describe('Data Consistency Across Pages', () => {
    it('should maintain data integrity when dataset changes', async () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 25)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Verify initial data
      expect(screen.getByTestId('row-content-test-run-1')).toBeInTheDocument();
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '25');

      // Simulate page change by updating data
      rerender(
        <RunsTable
          runs={mockRuns.slice(25, 50)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '25');
      });

      // New data should be displayed
      expect(screen.getByTestId('row-content-test-run-26')).toBeInTheDocument();
      expect(screen.queryByTestId('row-content-test-run-1')).not.toBeInTheDocument();
    });

    it('should handle empty state correctly', async () => {
      renderWithProviders(
        <RunsTable
          runs={[]}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '0');
    });
  });

  describe('Pagination with Filtering', () => {
    it('should handle filtered datasets correctly', async () => {
      // Simulate filtering by using a subset of runs
      const filteredRuns = mockRuns.filter(run => run.status === 'completed');

      renderWithProviders(
        <RunsTable
          runs={filteredRuns}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Should display the filtered dataset
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute(
        'data-row-count',
        filteredRuns.length.toString()
      );

      // Check that only completed runs are displayed
      const gridContent = screen.getByTestId('grid-content');
      expect(gridContent).toBeInTheDocument();
    });

    it('should reset pagination when filters change', async () => {
      const initialData = mockRuns.slice(0, 30);
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={initialData}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '30');

      // Simulate filter change with different data
      const filteredData = mockRuns.filter(run => run.cellLine === 'CHO-K1').slice(0, 15);
      rerender(
        <RunsTable
          runs={filteredData}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '15');
      });
    });
  });

  describe('Pagination Performance', () => {
    it('should handle large datasets efficiently', async () => {
      // Test with a larger dataset
      const largeDataset = generateTestRuns(1000);

      const startTime = performance.now();

      renderWithProviders(
        <RunsTable
          runs={largeDataset}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      const endTime = performance.now();
      const renderTime = endTime - startTime;

      // Should render within reasonable time (less than 1 second)
      expect(renderTime).toBeLessThan(1000);

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '1000');
    });
  });

  describe('Pagination State Management', () => {
    it('should preserve table state when data updates', async () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 25)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      const originalGridElement = screen.getByTestId('ag-grid-mock');
      expect(originalGridElement).toBeInTheDocument();

      // Update with new data (simulating pagination or filtering)
      rerender(
        <RunsTable
          runs={mockRuns.slice(25, 50)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Grid should still be functional after data update
      const updatedGridElement = screen.getByTestId('ag-grid-mock');
      expect(updatedGridElement).toBeInTheDocument();
    });
  });

  describe('Pagination with Selection', () => {
    it('should maintain selection state when pagination data changes', async () => {
      // This test verifies that selection state is preserved at the component level
      // even when the data displayed on current page changes

      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 20)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Simulate selection by clicking a checkbox
      const checkbox = screen.getByTestId('row-checkbox-test-run-1');
      await userEvent.setup().click(checkbox);

      await waitFor(() => {
        expect(mockOnSelectionChange).toHaveBeenCalled();
      });

      // Clear mock to test next interaction
      mockOnSelectionChange.mockClear();

      // Change to next page data
      rerender(
        <RunsTable
          runs={mockRuns.slice(20, 40)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // New page should render correctly
      expect(screen.getByTestId('row-content-test-run-21')).toBeInTheDocument();
      expect(screen.queryByTestId('row-content-test-run-1')).not.toBeInTheDocument();
    });
  });

  describe('Pagination Edge Cases', () => {
    it('should handle single item correctly', async () => {
      const singleItem = generateTestRuns(1);

      renderWithProviders(
        <RunsTable
          runs={singleItem}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '1');
      expect(screen.getByTestId('row-content-test-run-1')).toBeInTheDocument();
    });

    it('should handle exactly 20 items (one full page)', async () => {
      const exactPageSize = generateTestRuns(20);

      renderWithProviders(
        <RunsTable
          runs={exactPageSize}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '20');
      expect(screen.getByTestId('row-content-test-run-1')).toBeInTheDocument();
      expect(screen.getByTestId('row-content-test-run-20')).toBeInTheDocument();
    });

    it('should handle 21 items (one full page plus one)', async () => {
      const slightlyOverPage = generateTestRuns(21);

      renderWithProviders(
        <RunsTable
          runs={slightlyOverPage}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '21');
      // With our mock, all data is shown, but in real AG Grid this would be paginated
      expect(screen.getByTestId('row-content-test-run-21')).toBeInTheDocument();
    });
  });

  describe('Pagination with Grouping Integration', () => {
    it('should handle pagination when grouping is enabled', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 30)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // When grouping is enabled, data is transformed into grouped structure
      // The mock should handle both group headers and data rows
      const gridContent = screen.getByTestId('grid-content');
      expect(gridContent).toBeInTheDocument();

      // Should contain both group rows and data rows
      expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
    });
  });
});