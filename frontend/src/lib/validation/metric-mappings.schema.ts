import { z } from 'zod';

export const MappingConfirmationStateSchema = z.enum(['all', 'confirmed', 'unconfirmed']);
