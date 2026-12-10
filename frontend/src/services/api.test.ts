import { api, errorMessage, handleResponseError, isClientError, setUnauthorizedHandler } from './api';
import { httpError } from '../test/utils';

describe('api client', () => {
  afterEach(() => setUnauthorizedHandler(null));

  it('sends cookies and Django CSRF header', () => {
    expect(api.defaults.withCredentials).toBe(true);
    expect(api.defaults.xsrfCookieName).toBe('csrftoken');
    expect(api.defaults.xsrfHeaderName).toBe('X-CSRFToken');
    expect(api.defaults.baseURL).toBe('/api');
  });

  it('reports 401s on API calls with the server code', async () => {
    const handler = jest.fn();
    setUnauthorizedHandler(handler);
    await expect(handleResponseError(httpError(401, { code: 'session_replaced' }, '/files/'))).rejects.toBeTruthy();
    expect(handler).toHaveBeenCalledWith('session_replaced');
  });

  it('ignores 401s from auth endpoints and other statuses', async () => {
    const handler = jest.fn();
    setUnauthorizedHandler(handler);
    await expect(handleResponseError(httpError(401, {}, '/auth/me/'))).rejects.toBeTruthy();
    await expect(handleResponseError(httpError(401, {}, '/auth/login/'))).rejects.toBeTruthy();
    await expect(handleResponseError(httpError(404, {}, '/files/x/'))).rejects.toBeTruthy();
    expect(handler).not.toHaveBeenCalled();
  });

  it('extracts server messages', () => {
    expect(errorMessage(httpError(400, { detail: 'Nope.' }), 'fallback')).toBe('Nope.');
    expect(errorMessage(httpError(400, { username: ['Taken.'] }), 'fallback')).toBe('Taken.');
    expect(errorMessage(httpError(500, 'html'), 'fallback')).toBe('fallback');
    expect(errorMessage(new Error('x'), 'fallback')).toBe('fallback');
  });

  it('classifies retryable errors', () => {
    expect(isClientError(httpError(404))).toBe(true);
    expect(isClientError(httpError(422))).toBe(true);
    expect(isClientError(httpError(429))).toBe(false);
    expect(isClientError(httpError(503))).toBe(false);
    expect(isClientError(new Error('network'))).toBe(false);
  });
});
