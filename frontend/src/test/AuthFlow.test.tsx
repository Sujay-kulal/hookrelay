import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { JWT_STORAGE_KEY } from '@/api/client';
import * as endpoints from '@/api/endpoints';
import { ProtectedRoute } from '@/components/layout/ProtectedRoute';
import { AuthProvider } from '@/context/AuthContext';
import { ThemeProvider } from '@/context/ThemeContext';
import { LoginPage } from '@/pages/LoginPage';

describe('AuthFlow', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('redirects unauthenticated users to /login and stores JWT in sessionStorage on login', async () => {
    vi.spyOn(endpoints, 'loginUser').mockResolvedValue({
      access_token: 'test.jwt.token',
      token_type: 'bearer',
    });

    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <AuthProvider>
          <MemoryRouter initialEntries={['/overview']}>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route element={<ProtectedRoute />}>
                <Route path="/overview" element={<div>Overview Protected View</div>} />
              </Route>
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </ThemeProvider>
    );

    expect(screen.getByRole('heading', { name: /sign in to hookrelay/i })).toBeInTheDocument();

    const emailInput = screen.getByLabelText(/email/i);
    const passwordInput = screen.getByLabelText(/password/i);
    await user.clear(emailInput);
    await user.type(emailInput, 'alice@example.com');
    await user.clear(passwordInput);
    await user.type(passwordInput, 'supersecret');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => {
      expect(screen.getByText('Overview Protected View')).toBeInTheDocument();
    });
    expect(sessionStorage.getItem(JWT_STORAGE_KEY)).toBe('test.jwt.token');
  });
});
