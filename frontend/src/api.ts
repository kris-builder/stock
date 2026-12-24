import { researchEvents, riskDebateEvents } from './contract';
import type {
  CreateMLModelRequest, MLModelDetail, MLModelSummary, MLPromoteResponse,
  AnomaliesResponse, AttributionReview, FactorCatalogItem, LatestOverlayResponse, ResearchMemoryItem,
  RiskDebateEvent, RiskDebateRequest, RiskDebateRun,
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
    readonly details: Record<string, unknown> = {},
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

  async function stream(
    path: string, consume: (name: string, payload: string) => boolean, label: string, signal?: AbortSignal,
  ) {
    const { response, requestId } = await request(path, {
      signal, headers: { Accept: 'text/event-stream' },
    });
    const streamError = (message: string) => new ApiError(response.status, requestId, {
      code: 'INVALID_EVENT_STREAM', message, details: [],
    });
    if (!response.body || response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== 'text/event-stream') {
      throw streamError('服务未返回 SSE 事件流');
    }
    try {
      await readEvents(response.body, consume, label);
    } catch (error) {
      if (signal?.aborted) throw error;
      throw streamError(error instanceof Error ? error.message : '读取事件流失败');
    }
    return { requestId };
  }

  const strategyPath = (id: string) => '/strategies/' + encodeURIComponent(id);
  const mlPath = (id: string) => '/ml/models/' + encodeURIComponent(id);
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
    stream: (runId: string, onEvent: (event: ResearchEvent) => void, signal?: AbortSignal) =>
      stream('/research/runs/' + encodeURIComponent(runId) + '/stream',
        eventConsumer(researchEvents, ['run_completed', 'run_failed'],
          (data): data is ResearchEvent['data'] => isResearchData(data) && data.run_id === runId, onEvent, '研发'), '研发', signal),
    factorsCatalog: (family?: FactorCatalogItem['family']) =>
      json<{ items: FactorCatalogItem[] }>(withQuery('/factors/catalog', { family })),
    marketAnomalies: (params?: { symbols?: string; as_of_date?: string; portfolio_id?: string }) =>
      json<AnomaliesResponse>(withQuery('/market/anomalies', params)),
    researchMemory: (params?: { sota_only?: boolean; limit?: number }) =>
      json<{ items: ResearchMemoryItem[] }>(withQuery('/research/memory', params)),
    startRiskDebate: (body: RiskDebateRequest, key: string) => post<RiskDebateRun>('/risk/debates', body, key),
    streamRiskDebate: (debateId: string, onEvent: (event: RiskDebateEvent) => void, signal?: AbortSignal) =>
      stream('/risk/debates/' + encodeURIComponent(debateId) + '/stream',
        eventConsumer(riskDebateEvents, ['debate_completed', 'debate_failed'],
          (data): data is RiskDebateEvent['data'] => isRiskData(data) && data.debate_id === debateId, onEvent, '风控'), '风控', signal),
    latestRiskOverlay: (params?: { symbol?: string; as_of_date?: string }) =>
      json<LatestOverlayResponse>(withQuery('/risk/overlays/latest', params)),
    mlModels: () => json<{ items: MLModelSummary[] }>('/ml/models'),
    mlModel: (id: string) => json<MLModelDetail>(mlPath(id)),
    trainMlModel: (body: CreateMLModelRequest, key: string) => post<MLModelDetail>('/ml/models', body, key),
    evaluateMlModel: (id: string) => post<MLModelDetail>(mlPath(id) + '/evaluate', {}),
    promoteMlModel: (id: string, body: { initial_cash: string }, key: string) =>
      post<MLPromoteResponse>(mlPath(id) + '/promote', body, key),
    portfolios: () => json<{ items: PortfolioItem[] }>('/paper/portfolios'),
    dashboard: (id: string) => json<Dashboard>(paperPath(id) + '/dashboard'),
    runEod: (id: string, body: EodRequest, key: string) => post<EodResponse>(paperPath(id) + '/run-eod', body, key),
    paperReviews: (id: string, limit?: number) =>
      json<{ items: AttributionReview[] }>(withQuery(paperPath(id) + '/reviews', { limit })),
  };
}

export type Api = ReturnType<typeof createApi>;

function withQuery(path: string, params?: Record<string, string | number | boolean | undefined>) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined) query.set(key, String(value));
  }
  return query.size ? path + '?' + query : path;
}

function hasEventFields(fields: Record<string, unknown>, extraStrings: string[]) {
  const strings = ['event_id', 'timestamp', 'summary', 'estimated_cost_usd', ...extraStrings];
  const usage = fields.token_usage as Record<string, unknown> | null | undefined;
  return strings.every((field) => typeof fields[field] === 'string')
    && fields.payload !== null && typeof fields.payload === 'object' && !Array.isArray(fields.payload)
    && !!usage && ['prompt_tokens', 'completion_tokens', 'total_tokens'].every((field) => Number.isInteger(usage[field]));
}

function isResearchData(data: unknown): data is ResearchEvent['data'] {
  if (!data || typeof data !== 'object') return false;
  const fields = data as Record<string, unknown>;
  return hasEventFields(fields, ['run_id', 'node']) && Number.isInteger(fields.iteration);
}

function isRiskData(data: unknown): data is RiskDebateEvent['data'] {
  if (!data || typeof data !== 'object') return false;
  const fields = data as Record<string, unknown>;
  return hasEventFields(fields, ['debate_id']) &&
    (fields.role === null || typeof fields.role === 'string') &&
    Array.isArray(fields.evidence_ids) && fields.evidence_ids.every((id) => typeof id === 'string');
}

function eventConsumer<Name extends string, Data extends { event_id: string }>(
  names: readonly Name[], terminal: readonly Name[],
  matches: (data: unknown) => data is Data, onEvent: (event: { event: Name; data: Data }) => void, label: string,
) {
  const seen = new Set<string>();
  return (name: string, payload: string) => {
    const event = names.find((candidate) => candidate === name);
    if (!event || !payload) return false;
    const data: unknown = JSON.parse(payload);
    if (!matches(data)) throw new Error(label + '事件格式或运行编号不匹配');
    if (seen.has(data.event_id)) return false;
    seen.add(data.event_id);
    onEvent({ event, data });
    return terminal.includes(event);
  };
}

export async function readEvents(
  body: ReadableStream<Uint8Array>, consume: (name: string, payload: string) => boolean, label: string,
) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let skipLeadingLf = false;
  let eventName = '';
  let dataLines: string[] = [];

  function readLine(line: string) {
    if (!line) {
      const name = eventName;
      const payload = dataLines.join('\n');
      eventName = '';
      dataLines = [];
      return consume(name, payload);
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
      if (done) throw new Error(label + '事件流在运行结束前断开');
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
