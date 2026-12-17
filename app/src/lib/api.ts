import {demoRequest} from './demoData';
import {IS_DEMO} from './meta';

// Same-origin JSON API under /_vsl. A 401 means the 8-hour session ended:
// the page goes back to the login screen.
export class ApiError extends Error {
  status: number;
  auth: boolean;
  constructor(message: string, status: number, auth = false) {
    super(message);
    this.status = status;
    this.auth = auth;
  }
}

export function csrfToken(): string {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]');
  return meta ? meta.content : '';
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

// Logging out ends the session on the server first: data requests and their
// retry timers must stop before that, or they come back as 401 noise.
let page = new AbortController();
export function stopPageRequests(): void {
  page.abort();
}
export function resumePageRequests(): void {
  if (page.signal.aborted) page = new AbortController();
}

interface Options {
  /** Not tied to the page: used by the logout call itself. */
  own?: boolean;
}

export async function request<T>(path: string, signal?: AbortSignal, init: RequestInit = {}, options: Options = {}): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  const sources = [signal, options.own ? undefined : page.signal].filter((s): s is AbortSignal => !!s);
  for (const source of sources) {
    if (source.aborted) abort();
    else source.addEventListener('abort', abort, {once: true});
  }
  try {
    if (controller.signal.aborted) throw new DOMException('Запрос отменён', 'AbortError'); // nothing reaches the network
    if (IS_DEMO) return await demoRequest<T>(path);
    const response = await fetch('/_vsl' + path, {credentials: 'same-origin', cache: 'no-store', ...init, signal: controller.signal});
    if (response.status === 401) {
      location.assign('/_vsl/login');
      throw new ApiError('Сессия истекла', 401, true);
    }
    if (!response.ok) throw new ApiError('HTTP ' + response.status, response.status);
    return (await response.json()) as T;
  } finally {
    for (const source of sources) source.removeEventListener('abort', abort);
  }
}

export function post<T>(path: string, signal?: AbortSignal, options: Options = {}): Promise<T> {
  return request<T>(path, signal, {method: 'POST', headers: {'X-CSRF-Token': csrfToken()}}, options);
}
