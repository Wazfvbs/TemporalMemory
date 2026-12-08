/** Independent-backend HTTP boundary. Legacy clients keep their own protocol. */
import type {MessageCreate, QueryCreate, RunEvent, RunResponse, CurrentRunResponse} from './next-contracts';

export type SavedRun = RunResponse;
export type RequestOptions = {signal?: AbortSignal; requestKey?: string};

export class NextApiError extends Error {
  constructor(public code: string, public status: number, message: string,
              public details: unknown = null, public run: SavedRun | null = null) {
    super(message);
    this.name = 'NextApiError';
  }
}

const object = (value: unknown): Record<string, unknown> | null =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;

export const currentRun = (run: SavedRun): run is CurrentRunResponse => run.run_protocol !== 'next-runs-v1';
export const terminalRun = (state: string) => ['completed', 'failed', 'interrupted', 'cancelled'].includes(state);

export function decodeRun(value: unknown): SavedRun {
  const data = object(value);
  const knownKind = data?.kind === 'query' || data?.kind === 'write';
  const archived = data?.run_protocol === 'next-runs-v1' && knownKind;
  const current = data?.api_protocol === 'next-api-v1' &&
    ((data.run_protocol === 'next-runs-v2' && knownKind) ||
     (data.run_protocol === 'next-runs-v3' && data.kind === 'resolve'));
  if (!data || typeof data.run_id !== 'string' || (!archived && !current)) {
    throw new NextApiError('unsupported_run_protocol', 0, '运行协议不兼容，请核对前后端版本。', value);
  }
  return value as SavedRun;
}

export function decodeEvent(value: unknown): RunEvent {
  const data = object(value);
  if (!data || data.event_protocol !== 'next-events-v2' || typeof data.run_id !== 'string' ||
      !Number.isInteger(data.sequence) || typeof data.step_id !== 'string') {
    throw new NextApiError('unsupported_event_protocol', 0, '事件协议不兼容，正在读取保存的运行。', value);
  }
  return value as RunEvent;
}

export async function apiNext<T>(path: string, body?: unknown, signal?: AbortSignal,
                                 options: Omit<RequestOptions, 'signal'> = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (options.requestKey) headers['Idempotency-Key'] = options.requestKey;
  const response = await fetch(`/api/rebuild${path}`, {
    method: body === undefined ? 'GET' : 'POST', headers, signal,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data: unknown;
  try { data = JSON.parse(text); }
  catch { throw new NextApiError('invalid_http_response', response.status, `服务未返回有效 JSON（HTTP ${response.status}）。`); }
  if (!response.ok) {
    const envelope = object(data);
    const detail = envelope?.detail ?? data;
    const record = object(detail);
    const error = object(envelope?.error) ?? object(record?.error);
    const code = typeof error?.code === 'string' ? error.code :
      typeof detail === 'string' ? detail : `HTTP_${response.status}`;
    const message = typeof error?.message === 'string' ? error.message : code;
    const saved = envelope?.run ?? record?.run ?? (record?.run_id ? record : null);
    throw new NextApiError(code, response.status, message, data, saved ? decodeRun(saved) : null);
  }
  return data as T;
}

export async function readRun(runId: string, signal?: AbortSignal): Promise<SavedRun> {
  return decodeRun(await apiNext<unknown>(`/runs/${encodeURIComponent(runId)}`, undefined, signal));
}

export async function cancelQueuedRun(runId: string): Promise<SavedRun> {
  return decodeRun(await apiNext<unknown>(`/runs/${encodeURIComponent(runId)}/cancel`, {}));
}

export async function submitRun(sessionId: string, kind: 'write' | 'query',
                                body: MessageCreate | QueryCreate, key: string): Promise<SavedRun> {
  return decodeRun(await apiNext<unknown>(
    `/sessions/${encodeURIComponent(sessionId)}/${kind === 'write' ? 'messages' : 'queries'}?wait=false`,
    body, undefined, {requestKey: key},
  ));
}

export function mergeRunEvents(previous: RunEvent[], incoming: RunEvent[]): RunEvent[] {
  return [...new Map([...previous, ...incoming].map(event => [event.sequence, event])).values()]
    .sort((left, right) => left.sequence - right.sequence);
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
