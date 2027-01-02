import { ApiError, createIdempotencyKeys, readEvents } from './api';
import type { Transport } from './api';
import { parseChatEvent } from './copilot-contract';
import type {
  AddWatchlistItem, Breakdown, ChatEvent, ChatRequest, DailyBars, DeleteWatchlistItem, EodBrief,
  SymbolSearch, WatchlistItem, WatchlistPatch, WatchlistResponse,
} from './copilot-contract';

export function createCopilotApi(transport: Transport = (path, init) => fetch(path, init)) {
  async function request(path: string, init?: RequestInit) {
    const response = await transport('/api/copilot' + path, init);
    if (response.ok) return response;
    const body = await response.json().catch(() => null);
    const error = body?.error ?? body;
    throw new ApiError(response.status, response.headers.get('X-Request-Id'), {
      code: typeof error?.code === 'string' ? error.code : 'HTTP_ERROR',
      message: typeof error?.message === 'string' ? error.message : '暂时无法连接服务，请稍后重试。',
      details: Array.isArray(error?.details) ? error.details : [],
    }, error?.details && typeof error.details === 'object' && !Array.isArray(error.details) ? error.details : {});
  }

  async function json<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await request(path, init);
    return response.json();
  }

  const keys = createIdempotencyKeys();
  return {
    messages: (id: string, options: {limit?:number;before_seq?:number}={}, signal?: AbortSignal) => json<{items: import('./copilot-contract').HistoryMessage[];next_before_seq?:number}>(
      '/conversations/' + encodeURIComponent(id) + '/messages' + (Object.keys(options).length ? '?' + new URLSearchParams(Object.entries(options).map(([k,v])=>[k,String(v)])) : ''), { signal }),
    cancelChat: (id:string)=>json('/chat/cancel/'+encodeURIComponent(id),{method:'POST'}),
    personal: async <T>(path: string, body?: object, method?: string) => {
      const verb = method ?? (body !== undefined ? 'POST' : 'GET');
      if (verb === 'GET' && body === undefined) return json<T>('/' + path);
      const payload = body ?? {};
      const scope = verb + ' ' + path;
      const headers: Record<string, string> = { 'Idempotency-Key': keys.for(scope, payload) };
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      const response = await json<T>('/' + path, {
        method: verb,
        headers,
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      });
      keys.complete(scope, payload);
      return response;
    },
    research: <T>(path: string, signal?: AbortSignal) => json<T>('/research/' + path, { signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(30000)]) : AbortSignal.timeout(30000) }),
    async writeResearch<T>(path: string, body: object, method = 'POST') {
      const scope = method + ' ' + path;
      const data = await json<T>('/research/' + path, {
        method, signal: AbortSignal.timeout(30000), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': keys.for(scope, body) },
        body: JSON.stringify(body),
      });
      keys.complete(scope, body);
      return data;
    },
    archive: (id: string, document: string) =>
      request('/research/reports/' + encodeURIComponent(id) + '/documents/' + encodeURIComponent(document)).then(r => r.blob()),
    brief: (signal?: AbortSignal, tradeDate?: string) =>
      json<EodBrief>('/brief/eod' + (tradeDate ? '?' + new URLSearchParams({ trade_date: tradeDate }) : ''), { signal }),
    search: (query: string, signal?: AbortSignal) =>
      json<SymbolSearch>('/symbols/search?' + new URLSearchParams({ q: query, limit: '10' }), { signal }),
    watchlist: (signal?: AbortSignal) =>
      json<WatchlistResponse>('/watchlist', { signal }),
    add: (body: AddWatchlistItem, idempotencyKey?: string) =>
      json<WatchlistItem>('/watchlist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(idempotencyKey && { 'Idempotency-Key': idempotencyKey }) },
        body: JSON.stringify(body),
      }),
    patchWatch: (symbol: string, body: WatchlistPatch) =>
      json<WatchlistItem>('/watchlist/' + encodeURIComponent(symbol), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }),
    remove: (symbol: string, idempotencyKey?: string) =>
      json<DeleteWatchlistItem>('/watchlist/' + encodeURIComponent(symbol), {
        method: 'DELETE',
        headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
      }),
    bars: (symbol: string, signal?: AbortSignal) =>
      json<DailyBars>('/market/bars/' + encodeURIComponent(symbol) + '?days=120&adjust=qfq', { signal }),
    breakdown: (symbol: string, signal?: AbortSignal) =>
      json<Breakdown>('/financials/' + encodeURIComponent(symbol) + '/breakdown', { signal }),
    async chat(body: ChatRequest, onEvent: (event: ChatEvent) => void, signal?: AbortSignal) {
      const response = await request('/chat/stream', {
        method: 'POST', signal,
        headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!response.body || response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== 'text/event-stream') {
        throw new Error('对话服务未返回有效的事件流，请稍后重试。');
      }
      let runId: string | undefined;
      await readEvents(response.body, (name, payload) => {
        const message = parseChatEvent(name, payload);
        if (!message) return false;
        if (message.event === 'agent_start' && runId === undefined) {
          runId = message.data.run_id;
        } else if (runId === undefined || message.event === 'agent_start'
          || (message.event === 'done' && message.data.run_id !== runId)) {
          throw new Error('对话事件的运行编号不匹配，请重试。');
        }
        onEvent(message);
        return message.event === 'done';
      }, '对话');
    },
  };
}

export type CopilotApi = ReturnType<typeof createCopilotApi>;
