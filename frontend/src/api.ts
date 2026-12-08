import { researchEvents } from './contract';
import type {
  BacktestReport, BacktestRequest, BarsQuery, BarsResponse, CreatedStrategy, CreatedVersion,
  CreateStrategyRequest, CreateVersionRequest, Dashboard, EodRequest, EodResponse, ErrorBody,
  MarketSyncRequest, MarketSyncResponse, PortfolioItem, PromoteRequest, PromoteResponse,
  ResearchEvent, ResearchRequest, ResearchRun, StrategyDetail, StrategyItem,
} from './contract';

export type Transport = (path: string, init?: RequestInit) => Promise<Response>;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly requestId: string | null,
    readonly body: ErrorBody,
  ) {
    super(body.message);
  }
}

function isErrorBody(body: unknown): body is ErrorBody {
  return typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string'
    && 'message' in body && typeof body.message === 'string' && 'details' in body && Array.isArray(body.details);
}

export function createApi(transport: Transport = (path, init) => fetch(path, init)) {
  async function request(path: string, init?: RequestInit) {
    const response = await transport('/api/v1' + path, init);
    const requestId = response.headers.get('X-Request-Id');
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => null);
      throw new ApiError(response.status, requestId, isErrorBody(body) ? body : {
        code: 'HTTP_ERROR', message: response.statusText || '请求失败', details: [],
      });
    }
    return { response, requestId };
  }

  async function json<T>(path: string, init?: RequestInit) {
    const { response, requestId } = await request(path, init);
    try {
      return { data: await response.json() as T, requestId };
    } catch {
      throw new ApiError(response.status, requestId, {
        code: 'INVALID_RESPONSE', message: '服务返回了无法解析的 JSON', details: [],
      });
    }
  }

  function post<T>(path: string, body: object, key?: string) {
    const headers = new Headers({ 'Content-Type': 'application/json' });
    if (key !== undefined) headers.set('Idempotency-Key', key);
    return json<T>(path, { method: 'POST', headers, body: JSON.stringify(body) });
  }

  const strategyPath = (id: string) => '/strategies/' + encodeURIComponent(id);
  const paperPath = (id: string) => '/paper/portfolios/' + encodeURIComponent(id);
  return {
    sync: (body: MarketSyncRequest, key: string) => post<MarketSyncResponse>('/market/sync', body, key),
    bars: (query: BarsQuery) => json<BarsResponse>('/market/bars?' + new URLSearchParams({ ...query })),
    createStrategy: (body: CreateStrategyRequest) => post<CreatedStrategy>('/strategies', body),
    strategies: () => json<{ items: StrategyItem[] }>('/strategies'),
    strategy: (id: string) => json<StrategyDetail>(strategyPath(id)),
    createVersion: (id: string, body: CreateVersionRequest) => post<CreatedVersion>(strategyPath(id) + '/versions', body),
    backtest: (id: string, body: BacktestRequest) => post<BacktestReport>(strategyPath(id) + '/backtest', body),
    promote: (id: string, body: PromoteRequest, key: string) => post<PromoteResponse>(strategyPath(id) + '/promote', body, key),
    research: (body: ResearchRequest) => post<ResearchRun>('/research/runs', body),
    async stream(runId: string, onEvent: (event: ResearchEvent) => void, signal?: AbortSignal) {
      const { response, requestId } = await request('/research/runs/' + encodeURIComponent(runId) + '/stream', {
        signal, headers: { Accept: 'text/event-stream' },
      });
      const streamError = (message: string) => new ApiError(response.status, requestId, {
        code: 'INVALID_EVENT_STREAM', message, details: [],
      });
      if (!response.body || response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== 'text/event-stream') {
        throw streamError('服务未返回 SSE 事件流');
      }
      try {
        await readResearchEvents(response.body, runId, onEvent);
      } catch (error) {
        if (signal?.aborted) throw error;
        throw streamError(error instanceof Error ? error.message : '读取事件流失败');
      }
      return { requestId };
    },
    portfolios: () => json<{ items: PortfolioItem[] }>('/paper/portfolios'),
    dashboard: (id: string) => json<Dashboard>(paperPath(id) + '/dashboard'),
    runEod: (id: string, body: EodRequest, key: string) => post<EodResponse>(paperPath(id) + '/run-eod', body, key),
  };
}

export type Api = ReturnType<typeof createApi>;

function isResearchData(data: unknown): data is ResearchEvent['data'] {
  if (!data || typeof data !== 'object') return false;
  const fields = data as Record<string, unknown>;
  const strings = ['event_id', 'run_id', 'node', 'timestamp', 'summary', 'estimated_cost_usd'];
  const usage = fields.token_usage as Record<string, unknown> | null | undefined;
  return strings.every((field) => typeof fields[field] === 'string') && Number.isInteger(fields.iteration)
    && fields.payload !== null && typeof fields.payload === 'object' && !Array.isArray(fields.payload)
    && !!usage && ['prompt_tokens', 'completion_tokens', 'total_tokens'].every((field) => Number.isInteger(usage[field]));
}

async function readResearchEvents(
  body: ReadableStream<Uint8Array>, runId: string, onEvent: (event: ResearchEvent) => void,
) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const seen = new Set<string>();
  let pending = '';
  let skipLeadingLf = false;
  let eventName = '';
  let dataLines: string[] = [];

  function readLine(line: string) {
    if (!line) {
      const event = researchEvents.find((name) => name === eventName);
      const payload = dataLines.join('\n');
      eventName = '';
      dataLines = [];
      if (!event || !payload) return false;
      const data: unknown = JSON.parse(payload);
      if (!isResearchData(data) || data.run_id !== runId) throw new Error('研发事件格式或运行编号不匹配');
      if (seen.has(data.event_id)) return false;
      seen.add(data.event_id);
      onEvent({ event, data });
      return event === 'run_completed' || event === 'run_failed';
    }
    const separator = line.indexOf(':');
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '');
    if (field === 'event') eventName = value;
    if (field === 'data') dataLines.push(value);
    return false;
  }

  try {
    for (;;) {
      const { value, done } = await reader.read();
      const chunk = decoder.decode(value, { stream: !done });
      if (!chunk && !done) continue;
      pending += skipLeadingLf && chunk.startsWith('\n') ? chunk.slice(1) : chunk;
      skipLeadingLf = chunk.endsWith('\r');
      const lines = pending.split(/\r\n|\n|\r/);
      pending = lines.pop() ?? '';
      if (lines.some(readLine)) return;
      if (done) throw new Error('研发事件流在运行结束前断开');
    }
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function createIdempotencyKeys() {
  const keys = new Map<string, string>();
  const identity = (scope: string, body: object) => JSON.stringify([scope, body]);
  return {
    for(scope: string, body: object) {
      const request = identity(scope, body);
      const key = keys.get(request) ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
        byte.toString(16).padStart(2, '0')).join('');
      keys.set(request, key);
      return key;
    },
    complete(scope: string, body: object) {
      keys.delete(identity(scope, body));
    },
  };
}
