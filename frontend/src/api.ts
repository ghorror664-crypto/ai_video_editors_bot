export type Session = { access_token: string; token_type: string; user: User };
export type User = { id: string; telegram_id: number; first_name: string; username?: string; photo_url?: string };
export type Project = { id: string; title: string; created_at: string; asset_count: number; job_count: number };
export type Asset = { id: string; original_name: string; duration_seconds: number; width: number; height: number; size_bytes: number; has_audio: boolean };
export type Output = { id: string; target: 'long' | 'shorts'; duration_seconds: number; download_url: string; preview_url: string };
export type Job = { id: string; status: string; progress: number; stage: string; error?: string | null; created_at: string; outputs: Output[] };
export type ProjectDetail = { id: string; title: string; created_at: string; assets: Asset[]; jobs: Job[] };

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '';
let token = '';

export function setToken(value: string) { token = value; }
export function getToken() { return token; }

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !(init.body instanceof Blob) && !(init.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const response = await fetch(`${apiBase}${path}`, { ...init, headers });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try { detail = (await response.json()).detail ?? detail; } catch { /* use HTTP status */ }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export async function authenticate(initData: string): Promise<Session> {
  const response = await request<Session>('/api/v1/auth/telegram', { method: 'POST', body: JSON.stringify({ init_data: initData }) });
  setToken(response.access_token);
  return response;
}

export function apiUrl(path: string) { return `${apiBase}${path}`; }
