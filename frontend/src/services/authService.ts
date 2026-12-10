import { Me } from '../types/file';
import { api } from './api';

export const authService = {
  async me(): Promise<Me> {
    const response = await api.get<Me>('/auth/me/');
    return response.data;
  },
  /** Make sure the CSRF cookie exists before the first POST. */
  async primeCsrf(): Promise<void> {
    await api.get('/auth/me/', { validateStatus: () => true });
  },
  async login(username: string, password: string): Promise<Me> {
    const response = await api.post<Me>('/auth/login/', { username, password });
    return response.data;
  },
  async signup(username: string, password: string): Promise<Me> {
    const response = await api.post<Me>('/auth/signup/', { username, password });
    return response.data;
  },
  async logout(): Promise<void> {
    await api.post('/auth/logout/');
  },
};
