# API Layer Architecture Guide

## Overview

This document describes the type-safe API layer implementation in the FermPlot application. The API client provides automatic error handling, retries, request/response interceptors, and seamless integration with Zod validation schemas.

## Architecture Components

### Core Components

1. **APIClient** - The main client class that handles all HTTP requests
2. **Error Classes** - Typed error classes for different failure scenarios
3. **Interceptors** - Request/response middleware for cross-cutting concerns
4. **Endpoint Functions** - Domain-specific API functions with type safety
5. **Zod Integration** - Automatic response validation

## API Client Features

### 1. Type-Safe Requests

The API client is fully typed with TypeScript and integrates with Zod schemas:

```typescript
// Define response schema
const UserSchema = z.object({
  id: z.string(),
  name: z.string(),
  email: z.string().email(),
});

// Make type-safe request
const user = await apiClient.get('/users/123', {
  schema: UserSchema,
});
// user is typed as { id: string; name: string; email: string; }
```

### 2. Automatic Retries

The client implements intelligent retry logic with exponential backoff:

```typescript
await apiClient.get('/data', {
  retry: {
    times: 3,              // Retry up to 3 times
    delay: 1000,           // Base delay of 1 second
    shouldRetry: (error, attempt) => {
      // Custom retry logic
      if (error instanceof APIError) {
        return error.status >= 500; // Only retry server errors
      }
      return true; // Retry network errors
    },
  },
});
```

Default retry behavior:
- Retries on 5xx errors and network failures
- Uses exponential backoff with jitter
- Maximum of 3 attempts

### 3. Error Handling

Structured error classes for different failure types:

```typescript
try {
  const data = await apiClient.get('/resource');
} catch (error) {
  if (isAPIError(error)) {
    // Handle API errors (4xx, 5xx)
    console.log(error.status, error.statusText, error.body);
  } else if (isNetworkError(error)) {
    // Handle network failures
    console.log('Network error:', error.cause);
  } else if (isTimeoutError(error)) {
    // Handle timeouts
    console.log('Request timed out after', error.timeout, 'ms');
  } else if (isValidationError(error)) {
    // Handle validation failures
    console.log('Invalid response:', error.errors);
  }
}
```

### 4. Request/Response Interceptors

Interceptors provide a way to modify requests/responses globally:

```typescript
// Add authentication
interceptors.useRequestInterceptor((config) => {
  const token = getAuthToken();
  if (token) {
    config.headers = {
      ...config.headers,
      Authorization: `Bearer ${token}`,
    };
  }
  return config;
});

// Log response times
interceptors.useResponseInterceptor(async (response, request) => {
  const timing = response.headers.get('X-Response-Time');
  console.log(`${request.method} ${request.url} - ${timing}ms`);
  return response;
});

// Handle rate limiting
interceptors.useErrorInterceptor(async (error, request) => {
  if (error.message.includes('429')) {
    // Implement rate limit handling
  }
  return error;
});
```

### 5. Built-in Interceptors

The API layer includes several pre-built interceptors:

- **authInterceptor** - Adds authentication token from localStorage
- **csrfInterceptor** - Adds CSRF token for mutating requests
- **requestIdInterceptor** - Adds unique request ID for tracing
- **timingInterceptor** - Logs response times in development
- **retryAfterInterceptor** - Handles rate limiting headers
- **cacheInterceptor** - Caches GET responses (optional)
- **analyticsInterceptor** - Tracks API calls (optional)

## Endpoint Implementation

### Domain-Specific APIs

Each domain has its own endpoint file with typed functions:

```typescript
// src/lib/api/endpoints/bioprocess.ts
export const bioprocessAPI = {
  // List with pagination and filters
  list: (params?: {
    page?: number;
    pageSize?: number;
    filters?: BioprocessFilters;
  }) => apiClient.get<PaginatedResponse<BioprocessRow>>('/bioprocess/batches', {
    params,
    schema: BioprocessListResponseSchema,
  }),

  // Get single resource
  get: (id: string) =>
    apiClient.get<BioprocessBatch>(`/bioprocess/batches/${id}`, {
      schema: BioprocessBatchSchema,
    }),

  // Create with validation
  create: (data: CreateBioprocessDTO) =>
    apiClient.post<BioprocessBatch>('/bioprocess/batches', data, {
      schema: BioprocessBatchSchema,
    }),

  // Update partial data
  update: (id: string, data: UpdateBioprocessDTO) =>
    apiClient.patch<BioprocessBatch>(`/bioprocess/batches/${id}`, data, {
      schema: BioprocessBatchSchema,
    }),

  // Delete
  delete: (id: string) =>
    apiClient.delete<{ success: boolean }>(`/bioprocess/batches/${id}`),
};
```

### File Uploads

Special handling for file uploads:

```typescript
const filesAPI = {
  upload: async (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    
    return apiClient.upload<UploadResponse>('/files/upload', formData, {
      schema: UploadResponseSchema,
    });
  },

  uploadMultiple: async (files: File[]) => {
    const formData = new FormData();
    files.forEach((file, index) => {
      formData.append(`files[${index}]`, file);
    });
    
    return apiClient.upload<UploadResponse[]>('/files/upload/multiple', formData, {
      schema: z.array(UploadResponseSchema),
    });
  },
};
```

## Usage Patterns

### Basic Usage

```typescript
import { bioprocessAPI } from '@/lib/api';

// Simple GET request
const batches = await bioprocessAPI.list();

// With parameters
const filteredBatches = await bioprocessAPI.list({
  page: 1,
  pageSize: 20,
  filters: {
    status: 'active',
    phase: 'production',
  },
});

// Create new resource
const newBatch = await bioprocessAPI.create({
  name: 'Test Batch',
  bioreactorType: 'stirred-tank',
  metadata: {
    organism: 'E. coli',
    productName: 'Insulin',
    // ... other metadata
  },
});
```

### Error Handling

```typescript
import { isAPIError, isValidationError } from '@/lib/api';

try {
  const batch = await bioprocessAPI.get('invalid-id');
} catch (error) {
  if (isAPIError(error)) {
    if (error.status === 404) {
      // Handle not found
      showNotification('Batch not found');
    } else if (error.status === 403) {
      // Handle forbidden
      redirectToLogin();
    }
  } else if (isValidationError(error)) {
    // Handle validation error
    console.error('Invalid response format:', error.errors);
  }
}
```

### Custom Configuration

```typescript
// With custom timeout
const data = await apiClient.get('/long-running-task', {
  timeout: 60000, // 60 seconds
});

// Disable retries
const criticalData = await apiClient.post('/critical-operation', data, {
  retry: { times: 1 }, // No retries
});

// Custom headers
const response = await apiClient.get('/special-endpoint', {
  headers: {
    'X-Custom-Header': 'value',
  },
});
```

### Setting Up Interceptors

```typescript
// In your app initialization
import { setupDefaultInterceptors, interceptors } from '@/lib/api';

// Setup built-in interceptors
setupDefaultInterceptors();

// Add custom interceptor
const removeInterceptor = interceptors.useRequestInterceptor((config) => {
  // Add custom logic
  config.headers = {
    ...config.headers,
    'X-App-Version': '1.0.0',
  };
  return config;
});

// Remove interceptor when no longer needed
removeInterceptor();
```

## Testing

The API layer is fully tested with comprehensive test coverage:

### Mocking API Calls

```typescript
// Mock the API client
vi.mock('@/lib/api', () => ({
  bioprocessAPI: {
    list: vi.fn(),
    get: vi.fn(),
    create: vi.fn(),
  },
}));

// In your test
import { bioprocessAPI } from '@/lib/api';

it('should fetch bioprocess data', async () => {
  const mockData = [{ id: '1', name: 'Test Batch' }];
  vi.mocked(bioprocessAPI.list).mockResolvedValue({
    data: mockData,
    pagination: { page: 1, pageSize: 10, total: 1 },
  });

  // Test your component/hook
  const result = await fetchData();
  expect(result).toEqual(mockData);
});
```

### Testing Error Scenarios

```typescript
it('should handle API errors', async () => {
  vi.mocked(bioprocessAPI.get).mockRejectedValue(
    new APIError(404, 'Not Found', { message: 'Batch not found' })
  );

  // Test error handling
  await expect(getBatch('invalid-id')).rejects.toThrow(APIError);
});
```

## Best Practices

1. **Always Use Typed Endpoints**: Use the domain-specific API functions rather than raw client calls

2. **Handle All Error Types**: Consider all possible error scenarios (API, network, timeout, validation)

3. **Configure Retries Appropriately**: Adjust retry logic based on endpoint criticality

4. **Use Interceptors for Cross-Cutting Concerns**: Authentication, logging, and analytics should be handled via interceptors

5. **Validate Responses**: Always provide Zod schemas for response validation

6. **Set Appropriate Timeouts**: Configure timeouts based on expected response times

7. **Use Proper HTTP Methods**: Follow REST conventions (GET for reads, POST for creates, etc.)

## Environment Configuration

Configure the API client via environment variables:

```env
# Base API URL
NEXT_PUBLIC_API_URL=https://api.fermplot.com

# Default timeout (ms)
NEXT_PUBLIC_API_TIMEOUT=30000

# Enable request logging
NEXT_PUBLIC_API_DEBUG=true
```

## Migration Guide

If migrating from a different API approach:

1. Replace direct fetch calls with API client methods
2. Add Zod schemas for all API responses
3. Update error handling to use typed error classes
4. Move authentication logic to interceptors
5. Configure retry behavior based on your needs

## Conclusion

The API layer provides a robust, type-safe foundation for all client-server communication in the FermPlot application. By leveraging TypeScript, Zod validation, and intelligent error handling, it ensures reliable and maintainable API interactions throughout the application.