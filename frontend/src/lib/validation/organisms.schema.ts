import { z } from 'zod';

export const OrganismCodeSchema = z
  .string()
  .regex(/^[a-z][a-z0-9_]*$/)
  .max(50);
