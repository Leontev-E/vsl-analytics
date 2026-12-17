import {afterEach, describe, expect, it, vi} from 'vitest';
import {isAbort, post, request, resumePageRequests, stopPageRequests} from '../src/lib/api';

function ok(body: unknown) {
  return {status: 200, ok: true, json: async () => body} as unknown as Response;
}

describe('api client', () => {
  afterEach(() => {
    resumePageRequests();
    vi.unstubAllGlobals();
  });

  it('a stopped page sends no data requests (logout), but the logout call goes out', async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok({ok: true}));
    vi.stubGlobal('fetch', fetchMock);
    stopPageRequests();
    const error = await request('/api/stats?x=1').catch(e => e);
    expect(isAbort(error)).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    await post('/logout', undefined, {own: true});
    const [url, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
    expect(url).toBe('/_vsl/logout');
    expect((init as RequestInit).signal!.aborted).toBe(false);
  });

  it('stopping aborts requests already in flight and resuming re-enables them', async () => {
    let seen: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => {
      seen = init.signal!;
      return new Promise((_resolve, reject) => init.signal!.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))));
    }));
    const pending = request('/api/leads').catch(e => e);
    stopPageRequests();
    expect(isAbort(await pending)).toBe(true);
    expect(seen!.aborted).toBe(true);
    resumePageRequests();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(ok({status: 'ready'})));
    await expect(request('/api/leads')).resolves.toEqual({status: 'ready'});
  });

  it('a caller abort still cancels only that request', async () => {
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => (init.signal!.aborted ? Promise.reject(new DOMException('aborted', 'AbortError')) : Promise.resolve(ok(1)))));
    const controller = new AbortController();
    controller.abort();
    expect(isAbort(await request('/api/offers', controller.signal).catch(e => e))).toBe(true);
    await expect(request('/api/offers')).resolves.toBe(1);
  });
});
