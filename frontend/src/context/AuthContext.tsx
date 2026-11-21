/* eslint-disable react-refresh/only-export-components */
import React, {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  useMemo,
} from 'react';
import type {
  User,
  LoginCredentials,
  RegisterCredentials,
  AuthResponse,
  AuthContextType,
} from '../types/auth';
import {
  apiClient,
  getAccessToken,
  getRefreshToken,
  setTokens,
  clearTokens,
  setOnUnauthorizedCallback,
} from '../api/axios';

export const AuthContext = createContext<AuthContextType | undefined>(undefined);

export interface AuthProviderProps {
  children: React.ReactNode;
}

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);

  // Restore session on application startup
  useEffect(() => {
    // Notify AuthContext to reset state if 401 refresh fails in axios interceptor
    setOnUnauthorizedCallback(() => {
      setUser(null);
    });

    const restoreSession = async () => {
      const accessToken = getAccessToken();
      const refreshToken = getRefreshToken();

      if (!accessToken && !refreshToken) {
        setIsLoading(false);
        return;
      }

      try {
        const response = await apiClient.get<User>('/api/me/');
        setUser(response.data);
      } catch {
        clearTokens();
        setUser(null);
      } finally {
        setIsLoading(false);
      }
    };

    restoreSession();
  }, []);

  const login = useCallback(async (credentials: LoginCredentials): Promise<void> => {
    const response = await apiClient.post<AuthResponse>('/api/auth/login/', credentials);
    const { user: userData, tokens } = response.data;
    setTokens(tokens.access, tokens.refresh);
    setUser(userData);
  }, []);

  const register = useCallback(async (credentials: RegisterCredentials): Promise<void> => {
    const response = await apiClient.post<AuthResponse>('/api/auth/register/', credentials);
    const { user: userData, tokens } = response.data;
    setTokens(tokens.access, tokens.refresh);
    setUser(userData);
  }, []);

  const logout = useCallback(async (): Promise<void> => {
    try {
      const refreshToken = getRefreshToken();
      if (refreshToken) {
        await apiClient.post('/api/auth/logout/', {
          refresh: refreshToken,
        });
      }
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      clearTokens();
      setUser(null);
    }
  }, []);

  const isAuthenticated = !!user;

  const value = useMemo<AuthContextType>(
    () => ({
      user,
      isAuthenticated,
      isLoading,
      login,
      register,
      logout,
    }),
    [user, isAuthenticated, isLoading, login, register, logout]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

export default AuthContext;
