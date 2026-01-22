'use client';

import { IconReport } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function ReportsView() {
  return (
    <ComingSoon
      title="Reports & Insights"
      description="Generate comprehensive bioprocess reports, export data for regulatory submissions, and gain insights from your experiments."
      icon={IconReport}
      relatedLink={{
        label: 'View Analytics',
        href: '/analytics',
      }}
    />
  );
}
