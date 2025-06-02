# Zod Data Validation Guide

## Overview

This document describes the comprehensive data validation system implemented using Zod in the FermPlot application. The validation layer ensures type safety at runtime, prevents invalid data from entering the system, and provides clear error messages when validation fails.

## Architecture Decision

We chose Zod for data validation because:

1. **Runtime Type Safety**: Unlike TypeScript which only provides compile-time checks, Zod validates data at runtime
2. **Schema Inference**: Automatically generates TypeScript types from schemas, ensuring single source of truth
3. **Composability**: Schemas can be easily composed and extended
4. **Developer Experience**: Clear error messages and excellent TypeScript integration
5. **Performance**: Minimal overhead with efficient validation

## Schema Organization

```
src/lib/validation/
├── common.schema.ts       # Shared, reusable schemas
├── measurement.schema.ts  # Scientific measurement schemas
├── bioprocess.schema.ts   # Bioprocess-specific schemas
├── demo-data.schema.ts    # Schemas for demo/test data
├── file-upload.schema.ts  # File upload validation
├── user.schema.ts         # User and authentication schemas
├── equipment.schema.ts    # Equipment management schemas
├── report.schema.ts       # Reporting schemas
├── project.schema.ts      # Project and data library schemas
├── utils.ts              # Validation utilities
└── index.ts              # Public exports
```

## Core Schemas

### Common Schemas

These are building blocks used across the application:

```typescript
// Date range validation
DateRangeSchema: {
  start: ISO datetime string
  end: ISO datetime string
}

// Pagination for lists
PaginationSchema: {
  page: positive integer
  pageSize: positive integer (max 100)
  total: non-negative integer
}

// Data quality indicators
QualitySchema: 'good' | 'suspect' | 'bad'

// Batch ID format validation
BatchIdSchema: BATCH-YYYY-NNN (e.g., BATCH-2024-001)
```

**Reasoning**: These common patterns appear throughout the application. Centralizing them ensures consistency and reduces duplication.

### Measurement Schemas

Scientific measurement validation with proper units:

```typescript
MeasurementUnitSchema: 'g/L' | 'OD600' | 'pH' | '°C' | 'rpm' | 'L/min' | '%'

MeasurementSchema: {
  id: UUID
  timestamp: ISO datetime
  value: finite number
  unit: MeasurementUnit
  quality: Quality
  sensorId?: string
  notes?: string (max 500 chars)
}
```

**Reasoning**: 
- Strict unit validation prevents unit conversion errors
- Quality indicators allow tracking of data reliability
- Optional sensor ID enables equipment traceability
- Notes field limited to prevent database bloat

### Bioprocess Schemas

Domain-specific validation for bioprocessing data:

```typescript
BioreactorTypeSchema: 'stirred-tank' | 'airlift' | 'bubble-column' | 'membrane'
ProcessPhaseSchema: 'inoculation' | 'growth' | 'production' | 'harvest' | 'complete'

BioprocessMetadataSchema: {
  organism: string
  productName: string
  targetProduct: string
  mediaType: string
  temperature: 0-100°C
  pH: 0-14
  dissolvedOxygen: 0-100%
}

BioprocessBatchSchema: {
  id: BatchId
  name: 1-100 chars
  description?: max 500 chars
  bioreactorType: BioreactorType
  phase: ProcessPhase
  startDate: ISO datetime
  endDate?: ISO datetime
  metadata: BioprocessMetadata
  measurements: Measurement[]
  createdAt: ISO datetime
  updatedAt: ISO datetime
}
```

**Reasoning**:
- Enumerated types for bioreactor and phase ensure only valid values
- Temperature, pH, and DO have scientific limits enforced
- Optional endDate allows for ongoing processes
- Metadata captures essential process parameters

### File Upload Schemas

Secure file handling validation:

```typescript
AllowedFileTypesSchema: CSV | Excel | JSON | Text | PDF

FileUploadSchema: {
  name: 1-255 chars
  size: max 50MB
  type: AllowedFileType
  lastModified: timestamp
}

FileProcessingStatusSchema: 'pending' | 'processing' | 'completed' | 'failed'
```

**Reasoning**:
- Whitelist approach for file types prevents security issues
- Size limit prevents resource exhaustion
- Processing status enables async file handling feedback

### User and Team Schemas

Authentication and authorization validation:

```typescript
UserRoleSchema: 'admin' | 'scientist' | 'technician' | 'viewer'
UserStatusSchema: 'active' | 'inactive' | 'pending'

UserSchema: {
  id: UUID
  email: valid email
  name: 1-100 chars
  role: UserRole
  status: UserStatus
  department?: string
  lastLogin?: ISO datetime
  createdAt: ISO datetime
  updatedAt: ISO datetime
}
```

**Reasoning**:
- Role-based access control with clear hierarchy
- Status tracking for user lifecycle management
- Email validation ensures valid contact information

### Equipment Schemas

Equipment tracking and maintenance:

```typescript
EquipmentStatusSchema: 'operational' | 'maintenance' | 'offline' | 'decommissioned'

MaintenanceScheduleSchema: {
  frequency: 'daily' | 'weekly' | 'monthly' | 'quarterly' | 'annually'
  lastMaintenance: ISO datetime
  nextMaintenance: ISO datetime
  description?: string
}

CalibrationRecordSchema: {
  id: UUID
  date: ISO datetime
  performedBy: string
  result: 'pass' | 'fail' | 'adjusted'
  nextDue: ISO datetime
  notes?: string
}
```

**Reasoning**:
- Clear equipment states for operational planning
- Maintenance tracking ensures compliance
- Calibration records for quality assurance

### Report Schemas

Flexible reporting system:

```typescript
ReportTypeSchema: 'batch-summary' | 'quality-analysis' | 'productivity' | 
                  'compliance' | 'deviation' | 'custom'

ReportStatusSchema: 'draft' | 'review' | 'approved' | 'published' | 'archived'

ReportSectionSchema: {
  id: string
  title: string
  content: string
  order: number
  type: 'text' | 'chart' | 'table' | 'image'
  data?: record
}
```

**Reasoning**:
- Flexible section-based structure supports various report types
- Status workflow ensures proper review process
- Type field enables rich content rendering

## Validation Utilities

### safeParse
Safely parse data without throwing errors:

```typescript
const result = safeParse(schema, data, 'context');
if (result) {
  // Use validated data
} else {
  // Handle validation failure
}
```

### parseWithDefault
Parse with fallback value:

```typescript
const config = parseWithDefault(ConfigSchema, userInput, defaultConfig);
```

### validateResponse
Validate API responses:

```typescript
const data = await validateResponse(response, ResponseSchema);
```

## Integration Patterns

### Data Fetching
```typescript
export async function fetchData() {
  try {
    const rawData = await fetch('/api/data');
    const validatedData = DataSchema.parse(rawData);
    return validatedData;
  } catch (error) {
    if (error instanceof z.ZodError) {
      console.error('Invalid data format:', error.errors);
      // Handle validation error
    }
    throw error;
  }
}
```

### Form Validation
```typescript
const FormSchema = z.object({
  email: z.string().email(),
  password: z.string().min(8),
});

function validateForm(data: unknown) {
  const result = FormSchema.safeParse(data);
  if (!result.success) {
    return { errors: result.error.flatten() };
  }
  return { data: result.data };
}
```

### API Boundaries
```typescript
export async function apiHandler(req: Request) {
  const body = await req.json();
  const validated = RequestSchema.parse(body);
  
  // Process validated data
  const result = await processData(validated);
  
  return Response.json(
    ResponseSchema.parse(result)
  );
}
```

## Best Practices

1. **Validate at Boundaries**: Always validate data entering the system (API responses, user input, file uploads)

2. **Use Type Inference**: Let Zod generate TypeScript types:
   ```typescript
   export type User = z.infer<typeof UserSchema>;
   ```

3. **Compose Schemas**: Build complex schemas from simpler ones:
   ```typescript
   const ExtendedUserSchema = UserSchema.extend({
     permissions: z.array(z.string()),
   });
   ```

4. **Provide Context**: Use context parameter in safeParse for better error tracking

5. **Handle Errors Gracefully**: Always have fallback behavior for validation failures

6. **Document Constraints**: Use schema descriptions and error messages:
   ```typescript
   z.string().regex(
     /^BATCH-\d{4}-\d{3}$/,
     'Invalid batch ID format. Expected: BATCH-YYYY-NNN'
   );
   ```

## Testing Strategy

All schemas should be tested for:

1. **Valid Cases**: Ensure correct data passes validation
2. **Invalid Cases**: Ensure incorrect data is rejected
3. **Edge Cases**: Test boundary values and optional fields
4. **Error Messages**: Verify helpful error messages are provided
5. **Integration**: Test with actual data sources

Example test:
```typescript
describe('BatchIdSchema', () => {
  it('should validate correct format', () => {
    expect(() => BatchIdSchema.parse('BATCH-2024-001')).not.toThrow();
  });
  
  it('should reject invalid format', () => {
    expect(() => BatchIdSchema.parse('BATCH-24-001')).toThrow();
  });
});
```

## Future Considerations

1. **Performance Monitoring**: Track validation performance for large datasets
2. **Schema Versioning**: Plan for schema evolution and migrations
3. **Custom Validators**: Add domain-specific validation rules as needed
4. **Error Reporting**: Integrate with error tracking service
5. **Schema Documentation**: Auto-generate API documentation from schemas

## Conclusion

The Zod validation layer provides a robust foundation for data integrity throughout the FermPlot application. By validating data at runtime, we catch errors early, provide clear feedback, and maintain type safety from external sources through to the UI.