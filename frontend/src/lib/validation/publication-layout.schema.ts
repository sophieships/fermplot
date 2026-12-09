import { z } from 'zod';

export const DEFAULT_PUBLICATION_LAYOUT = { width: 'full', page_break_before: false } as const;

export const PublicationLayoutSchema = z
  .object({
    width: z.enum(['full', 'half']).default(DEFAULT_PUBLICATION_LAYOUT.width),
    page_break_before: z.boolean().default(DEFAULT_PUBLICATION_LAYOUT.page_break_before),
  })
  .strict();

export type PublicationLayout = z.infer<typeof PublicationLayoutSchema>;
