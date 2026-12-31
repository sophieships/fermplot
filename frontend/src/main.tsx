import './zod-config';
import '@fontsource-variable/geist';
import '@fontsource/jetbrains-mono/400.css';
import '@fontsource/jetbrains-mono/500.css';
import './globals.css';
import { RouterProvider } from '@tanstack/react-router';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ErrorFallbackCard } from '@/components/feature-error-boundary';
import { authAPI } from '@/lib/api/endpoints/auth';
import { setAuthMode, setPrivacyNoticeUrl } from '@/lib/auth-mode';
import { asError, logError } from '@/lib/error-utils';
import { createAppRouter } from '@/router';

const root = createRoot(document.getElementById('root') as HTMLElement);

authAPI.mode().then(
  ({ mode, privacy_notice_url, oidc }) => {
    setAuthMode(mode, oidc);
    setPrivacyNoticeUrl(privacy_notice_url ?? null);
    root.render(
      <StrictMode>
        <RouterProvider router={createAppRouter()} />
      </StrictMode>
    );
  },
  (error: unknown) => {
    logError(error, { operation: 'loadAuthMode' });
    root.render(
      <ErrorFallbackCard
        error={asError(error)}
        reset={() => window.location.reload()}
        featureName="fermPlot"
        minHeightClassName="min-h-screen"
      />
    );
  }
);
