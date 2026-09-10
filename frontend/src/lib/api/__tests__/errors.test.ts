import { describe, expect, it } from 'vitest';
import {
  APIError,
  isAPIError,
  isAccessRefusal,
  isNetworkError,
  isTimeoutError,
  isValidationError,
  NetworkError,
  TimeoutError,
  ValidationError,
} from '../errors';

describe('API Errors', () => {
  describe('APIError', () => {
    it('should create APIError with correct properties', () => {
      const error = new APIError(404, 'Not Found', { message: 'Resource not found' });

      expect(error).toBeInstanceOf(Error);
      expect(error).toBeInstanceOf(APIError);
      expect(error.name).toBe('APIError');
      expect(error.status).toBe(404);
      expect(error.statusText).toBe('Not Found');
      expect(error.body).toEqual({ message: 'Resource not found' });
      expect(error.message).toBe('API Error: 404 Not Found');
    });

    it('should work without body', () => {
      const error = new APIError(500, 'Internal Server Error');

      expect(error.body).toBeUndefined();
      expect(error.message).toBe('API Error: 500 Internal Server Error');
    });
  });

  describe('NetworkError', () => {
    it('should create NetworkError with correct properties', () => {
      const cause = new TypeError('Failed to fetch');
      const error = new NetworkError('Network request failed', cause);

      expect(error).toBeInstanceOf(Error);
      expect(error).toBeInstanceOf(NetworkError);
      expect(error.name).toBe('NetworkError');
      expect(error.message).toBe('Network request failed');
      expect(error.cause).toBe(cause);
    });

    it('should work without cause', () => {
      const error = new NetworkError('Connection lost');

      expect(error.cause).toBeUndefined();
      expect(error.message).toBe('Connection lost');
    });
  });

  describe('ValidationError', () => {
    it('should create ValidationError with correct properties', () => {
      const errors = [
        { path: ['name'], message: 'Required' },
        { path: ['age'], message: 'Must be positive' },
      ];
      const error = new ValidationError('Validation failed', errors);

      expect(error).toBeInstanceOf(Error);
      expect(error).toBeInstanceOf(ValidationError);
      expect(error.name).toBe('ValidationError');
      expect(error.message).toBe('Validation failed');
      expect(error.errors).toBe(errors);
    });
  });

  describe('TimeoutError', () => {
    it('should create TimeoutError with correct properties', () => {
      const error = new TimeoutError('Request timed out', 5000);

      expect(error).toBeInstanceOf(Error);
      expect(error).toBeInstanceOf(TimeoutError);
      expect(error.name).toBe('TimeoutError');
      expect(error.message).toBe('Request timed out');
      expect(error.timeout).toBe(5000);
    });
  });

  describe('Error type guards', () => {
    it('recognizes access refusals only on API errors', () => {
      for (const status of [401, 403, 404]) {
        expect(isAccessRefusal(new APIError(status, 'Refused'))).toBe(true);
        expect(isAccessRefusal({ status })).toBe(false);
        expect(isAccessRefusal({ status: String(status) })).toBe(false);
      }
      for (const error of [
        new APIError(412, 'Changed'),
        new APIError(500, 'Failed'),
        new ValidationError('Invalid', []),
        null,
        undefined,
      ]) {
        expect(isAccessRefusal(error)).toBe(false);
      }
    });

    it('should identify APIError correctly', () => {
      const apiError = new APIError(404, 'Not Found');
      const networkError = new NetworkError('Failed');
      const genericError = new Error('Generic');

      expect(isAPIError(apiError)).toBe(true);
      expect(isAPIError(networkError)).toBe(false);
      expect(isAPIError(genericError)).toBe(false);
      expect(isAPIError(null)).toBe(false);
      expect(isAPIError(undefined)).toBe(false);
    });

    it('should identify NetworkError correctly', () => {
      const networkError = new NetworkError('Failed');
      const apiError = new APIError(404, 'Not Found');
      const genericError = new Error('Generic');

      expect(isNetworkError(networkError)).toBe(true);
      expect(isNetworkError(apiError)).toBe(false);
      expect(isNetworkError(genericError)).toBe(false);
      expect(isNetworkError(null)).toBe(false);
    });

    it('should identify ValidationError correctly', () => {
      const validationError = new ValidationError('Invalid', []);
      const apiError = new APIError(404, 'Not Found');
      const genericError = new Error('Generic');

      expect(isValidationError(validationError)).toBe(true);
      expect(isValidationError(apiError)).toBe(false);
      expect(isValidationError(genericError)).toBe(false);
      expect(isValidationError(null)).toBe(false);
    });

    it('should identify TimeoutError correctly', () => {
      const timeoutError = new TimeoutError('Timeout', 5000);
      const apiError = new APIError(404, 'Not Found');
      const genericError = new Error('Generic');

      expect(isTimeoutError(timeoutError)).toBe(true);
      expect(isTimeoutError(apiError)).toBe(false);
      expect(isTimeoutError(genericError)).toBe(false);
      expect(isTimeoutError(null)).toBe(false);
    });
  });
});
