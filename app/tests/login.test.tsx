import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {LoginPage} from '../src/login/LoginPage';

function respond(status: number, body?: unknown, type: ResponseType = 'basic') {
  return {status, type, ok: status >= 200 && status < 300, json: async () => body, text: async () => ''} as unknown as Response;
}

describe('login page', () => {
  let assign: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    document.head.innerHTML = '<meta name="csrf-token" content="token-1">';
    assign = vi.fn();
    Object.defineProperty(window, 'location', {value: {assign}, writable: true, configurable: true});
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  async function submit(password: string) {
    render(<LoginPage />);
    fireEvent.change(screen.getByPlaceholderText('Введите пароль'), {target: {value: password}});
    fireEvent.submit(screen.getByPlaceholderText('Введите пароль').closest('form')!);
  }

  it('posts the form token and opens the dashboard on the 303 redirect', async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(0, null, 'opaqueredirect'));
    vi.stubGlobal('fetch', fetchMock);
    await submit('secret');
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/_vsl/dashboard'));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/_vsl/login');
    expect(init.redirect).toBe('manual');
    expect(String(init.body)).toBe('csrf=token-1&password=secret');
  });

  it('says the password is wrong on 403', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond(403, {error: 'invalid password'})));
    await submit('nope');
    expect(await screen.findByText('Неверный пароль')).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it('explains the 15-minute lock on 429', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond(429, {error: 'rejected'})));
    await submit('x');
    expect(await screen.findByText('Слишком много попыток')).toBeTruthy();
  });

  it('renews an expired form token once and retries silently', async () => {
    const page = '<html><head><meta name="csrf-token" content="token-2"></head></html>';
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(respond(403, {error: 'login expired'}))
      .mockResolvedValueOnce({status: 200, ok: true, text: async () => page} as unknown as Response)
      .mockResolvedValueOnce(respond(0, null, 'opaqueredirect'));
    vi.stubGlobal('fetch', fetchMock);
    await submit('secret');
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/_vsl/dashboard'));
    expect(String(fetchMock.mock.calls[2][1].body)).toBe('csrf=token-2&password=secret');
  });
});
