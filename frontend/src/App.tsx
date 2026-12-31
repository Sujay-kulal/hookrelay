import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AppShell } from '@/components/layout/AppShell';
import { ProtectedRoute } from '@/components/layout/ProtectedRoute';
import { AuthProvider } from '@/context/AuthContext';
import { ThemeProvider } from '@/context/ThemeContext';
import { ApiKeysPage } from '@/pages/ApiKeysPage';
import { DeliveriesPage } from '@/pages/DeliveriesPage';
import { EndpointsPage } from '@/pages/EndpointsPage';
import { EventDetailPage } from '@/pages/EventDetailPage';
import { LandingPage } from '@/pages/LandingPage';
import { LoginPage } from '@/pages/LoginPage';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { OverviewPage } from '@/pages/OverviewPage';
import { RegisterPage } from '@/pages/RegisterPage';
import { SendEventPage } from '@/pages/SendEventPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <AuthProvider>
          <BrowserRouter>
            <Routes>
              <Route path="/" element={<LandingPage />} />
              <Route path="/login" element={<LoginPage />} />
              <Route path="/register" element={<RegisterPage />} />

              <Route element={<ProtectedRoute />}>
                <Route element={<AppShell />}>
                  <Route path="/overview" element={<OverviewPage />} />
                  <Route path="/api-keys" element={<ApiKeysPage />} />
                  <Route path="/endpoints" element={<EndpointsPage />} />
                  <Route path="/send-event" element={<SendEventPage />} />
                  <Route path="/deliveries" element={<DeliveriesPage />} />
                  <Route path="/deliveries/:id" element={<EventDetailPage />} />
                </Route>
              </Route>

              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </BrowserRouter>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
