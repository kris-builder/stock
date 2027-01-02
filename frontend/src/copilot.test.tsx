import { parseChatEvent } from './copilot-contract';
// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createCopilotApi } from './copilot-api';
import type { Breakdown, EodBrief, SymbolListing, WatchlistItem } from './copilot-contract';
import { RESEARCH_DISCLAIMER } from './copilot-ui';
import { Workbench } from './copilot-workbench';

vi.mock('./charts', () => ({
  Chart: ({ label, data }: { label: string; data: { bars: Array<{ close: string }> } }) =>
    <div aria-label={label}>{data.bars[0].close}</div>,
}));

const citation = {
  title: '季度报告原文', source_name: '巨潮资讯', source_url: 'https://example.invalid/report',
  published_at: '2026-10-26',
};

const stock: SymbolListing = {
  symbol: '830799.BJ', code: '830799', name: '艾融软件', asset_type: 'stock', exchange: 'BJ', industry: '软件',
};
const etf: SymbolListing = {
  symbol: '159915.SZ', code: '159915', name: '创业板 ETF', asset_type: 'etf', exchange: 'SZ', industry: null,
};

function watchItem(item: SymbolListing, overrides?: Partial<WatchlistItem>): WatchlistItem {
  return {
    id: item.symbol, symbol: item.symbol, name: item.name, asset_type: item.asset_type, group_name: '默认自选',
    latest_close: null, pct_chg: null, volume: null, amount: null, trade_date: null, is_anomaly: false,
    cache_status: 'empty', created_at: '2026-12-13T08:00:00Z', ...overrides,
  };
}

const brief: EodBrief = {
  trade_date: '2026-12-12', generated_at: '2026-12-13T08:00:00Z', watchlist_count: 1, anomaly_count: 1,
  prompt_chips: ['这只 ETF 为什么放量？', '看看最新财报', '还有哪些风险？'],
  items: [{
    symbol: etf.symbol, name: etf.name, close: '2.231', pct_chg: '4.253', volume_ratio: '2.151',
    anomaly_tags: ['涨幅超3%', '放量异动'], attribution: '暂未查到直接公开公告催化', citations: [citation],
  }],
  disclaimer: RESEARCH_DISCLAIMER,
};

const breakdown: Breakdown = {
  status: 'OK', symbol: stock.symbol, name: stock.name, summary: '收入同比增长，现金流承压。',
  beats: ['收入增长 16.91%'], risks: ['经营现金流缩减'],
  metrics: [{
    report_period: '2026-09-30', report_type: 'Q3', revenue: '123123000000.00', revenue_yoy_pct: '16.91',
    net_profit: '60828000000.00', net_profit_yoy_pct: '15.04', roe_pct: '26.15', gross_margin_pct: '91.53',
    operating_cashflow: '44421000000.00', pe_ttm: '21.30', pb: null,
  }],
  citations: [citation, { ...citation, source_url: 'javascript:alert(1)' }], disclaimer: RESEARCH_DISCLAIMER,
};

function json(data: unknown, status = 200) {
  return Response.json(data, { status });
}

let root: Root;
let host: HTMLDivElement;
const actEnvironment = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };

beforeEach(() => {
  window.history.replaceState(null,'','/');
  actEnvironment.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  actEnvironment.IS_REACT_ACT_ENVIRONMENT = undefined;
  vi.useRealTimers();
});

async function mount(transport: Parameters<typeof createCopilotApi>[0]) {
  await act(async () => root.render(<Workbench api={createCopilotApi(transport)} />));
}

function button(label: string, container: ParentNode = host) {
  const found = [...container.querySelectorAll('button')].find((node) =>
    !node.closest('[hidden]') && (node.getAttribute('aria-label') ?? node.textContent?.trim()) === label);
  if (!found) throw new Error('找不到按钮 ' + label);
  return found;
}

async function click(label: string) {
  await act(async () => button(label).click());
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

async function type(selector: string, value: string) {
  await act(async () => {
    const input = host.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
    const prototype = input instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    Object.getOwnPropertyDescriptor(prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

describe('投研搭子工作台', () => {
  it('defaults to research and shows three navigation entries with an empty-watchlist link', async () => {
    const transport = vi.fn(async (path: string) => path === '/api/copilot/brief/eod'
      ? json({ ...brief, watchlist_count: 0, anomaly_count: 0, items: [], prompt_chips: [] })
      : json({ items: [], as_of: brief.generated_at }));
    await mount(transport);
    const nav = host.querySelector('nav')!;
    expect([...nav.querySelectorAll('button')].map((node) => node.textContent)).toEqual(['投研搭子', '个股深度研究', '我的自选与持仓']);
    expect(nav.querySelector('[aria-current="page"]')?.textContent).toBe('投研搭子');
    expect(host.querySelector('main h1')?.textContent).toBe('投研搭子');
    expect(host.textContent).toContain('加入关注的 A 股或 ETF');
    expect(host.textContent).not.toMatch(/量化模型|因子库|模拟盘|量化风控|量化诊断|行情数仓|策略研发/);
    expect(transport.mock.calls.map(([url]) => url)).toEqual(['/api/copilot/brief/eod','/api/copilot/conversations/main/messages','/api/copilot/notifications']);
    await click('添加自选');
    expect(nav.querySelector('[aria-current="page"]')?.textContent).toBe('我的自选与持仓');
    expect(host.querySelector('main h1')?.textContent).toBe('我的自选与持仓');
    expect(host.textContent).toContain('还没有自选');
  });

  it('shows loading and a recoverable fallback when the brief endpoint is unavailable', async () => {
    let resolve!: (response: Response) => void;
    const first = new Promise<Response>((fulfill) => { resolve = fulfill; });
    const transport = vi.fn().mockReturnValueOnce(first).mockImplementation(async () => json(brief));
    await mount(transport);
    expect(host.textContent).toContain('正在读取异动简报');
    await act(async () => resolve(json({ error: { code: 'DATA_SOURCE_UNAVAILABLE', message: '暂不可用', details: [] } }, 503)));
    expect(host.textContent).toContain('异动简报暂不可用');
    expect(button('管理自选')).toBeTruthy();
    await click('重试简报');
    expect(host.textContent).toContain('+4.25%');
    expect(host.textContent).toContain('2.15 倍');
    expect(host.textContent).toContain(brief.items[0].attribution);
    expect(host.querySelector('a')?.href).toBe(citation.source_url);
    const chips = host.querySelector('[aria-label="快捷提问"]')!;
    expect([...chips.querySelectorAll('button')].map((node) => node.textContent)).toEqual(brief.prompt_chips);
  });

  it('searches Beijing A-shares and ETFs and persists watchlist add and remove through the contract', async () => {
    vi.useFakeTimers();
    const negative = watchItem(stock, { latest_close: '11.234', pct_chg: '-3.218', is_anomaly: true, cache_status: 'stale' });
    const positive = watchItem(etf, { latest_close: '2.153', pct_chg: '1.823', cache_status: 'fresh' });
    const transport = vi.fn(async (path: string, options?: RequestInit) => {
      if (path === '/api/copilot/brief/eod') return json(brief);
      if (path === '/api/copilot/watchlist' && options?.method === 'POST') return json(positive, 201);
      if (path === '/api/copilot/watchlist') return json({ items: [negative], as_of: brief.generated_at });
      if (path === '/api/copilot/watchlist/' + etf.symbol && options?.method === 'DELETE') return json({ deleted: true, symbol: etf.symbol });
      const query = new URL(path, 'https://example.invalid').searchParams.get('q');
      return json({ items: query === '8307' ? [stock] : [etf], source: 'catalog_cache', as_of: brief.generated_at });
    });
    await mount(transport);
    await click('我的自选与持仓');
    expect(host.querySelector('.market-down')?.textContent).toBe('-3.22%');
    expect(host.textContent).toContain('行情待更新');
    expect(host.textContent).toContain('盘后异动');
    await type('#symbol-query', '8307');
    await act(async () => vi.advanceTimersByTimeAsync(180));
    expect(button('艾融软件已自选').disabled).toBe(true);
    expect(transport).toHaveBeenCalledWith('/api/copilot/symbols/search?q=8307&limit=10', expect.anything());
    await type('#symbol-query', ' 创业板 ');
    await act(async () => vi.advanceTimersByTimeAsync(180));
    expect(transport).toHaveBeenCalledWith('/api/copilot/symbols/search?q=%E5%88%9B%E4%B8%9A%E6%9D%BF&limit=10', expect.anything());
    await click('添加创业板 ETF');
    const post = transport.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(post[0]).toBe('/api/copilot/watchlist');
    expect(JSON.parse(post[1]?.body as string)).toEqual({
      symbol: etf.symbol, name: etf.name, asset_type: 'etf', group_name: '默认自选',
    });
    expect(host.querySelector('.cp-watchlist .market-up')?.textContent).toBe('+1.82%');
    expect(button('创业板 ETF已自选').disabled).toBe(true);
    await click('移除创业板 ETF');
    expect(transport).toHaveBeenCalledWith('/api/copilot/watchlist/159915.SZ', expect.objectContaining({ method: 'DELETE' }));
    expect(host.querySelector('.cp-watchlist')?.textContent).not.toContain(etf.symbol);
    expect(button('添加创业板 ETF').disabled).toBe(false);
  });

  it('ignores out-of-order symbol lookups and clears results when the search is emptied', async () => {
    vi.useFakeTimers();
    let oldResponse!: (value: Response) => void;
    let oldSignal: AbortSignal | null | undefined;
    await mount(async (path, options) => {
      if (path === '/api/copilot/brief/eod') return json(brief);
      if (path === '/api/copilot/watchlist') return json({ items: [], as_of: brief.generated_at });
      if (path.includes('q=ar')) {
        oldSignal = options?.signal;
        return new Promise((resolve) => { oldResponse = resolve; });
      }
      return json({ items: [etf], source: 'catalog_cache', as_of: brief.generated_at });
    });
    await click('我的自选与持仓');
    await type('#symbol-query', 'ar');
    await act(async () => vi.advanceTimersByTimeAsync(180));
    await type('#symbol-query', 'cyb');
    await act(async () => vi.advanceTimersByTimeAsync(180));
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => oldResponse(json({ items: [stock], source: 'catalog_cache', as_of: brief.generated_at })));
    expect(host.querySelector('.cp-search-results')?.textContent).toContain(etf.name);
    expect(host.querySelector('.cp-search-results')?.textContent).not.toContain(stock.name);
    await type('#symbol-query', '');
    expect(host.querySelector('.cp-search-results')).toBeNull();
  });

  it('passes exact daily K-line data to the existing chart and renders dated, clickable financial evidence', async () => {
    const transport = vi.fn(async (path: string) => {
      if (path === '/api/copilot/brief/eod') return json(brief);
      if (path === '/api/copilot/watchlist') return json({ items: [watchItem(stock)], as_of: brief.generated_at });
      if (path.includes('/market/bars/')) return json({
        symbol: stock.symbol, name: stock.name, asset_type: 'stock', adjust: 'qfq', source: 'local_cache', as_of: '2026-12-12',
        bars: [{ trade_date: '2026-12-12', open: '11.0', high: '11.25', low: '10.9', close: '11.23', volume: 42, amount: '461.94', pct_chg: '2.09' }],
      });
      return json(breakdown);
    });
    await mount(transport);
    await click('我的自选与持仓');
    await click(stock.name + stock.symbol + ' · A 股');
    expect(transport).toHaveBeenCalledWith('/api/copilot/market/bars/830799.BJ?days=120&adjust=qfq', expect.anything());
    expect(host.querySelector('[aria-label="艾融软件日 K 线"]')?.textContent).toBe('11.23');
    await click('财报白话拆解');
    expect(transport).toHaveBeenCalledWith('/api/copilot/financials/830799.BJ/breakdown', expect.anything());
    const panel = host.querySelector('#financial-breakdown')!;
    for (const value of [breakdown.summary, breakdown.beats[0], breakdown.risks[0], '+16.91%', '26.15%', '2026-09-30', 'Q3',
      '¥123,123,000,000.00', '21.30', '—', RESEARCH_DISCLAIMER]) expect(panel.textContent).toContain(value);
    expect(panel.querySelectorAll('a')).toHaveLength(1);
    expect(panel.querySelector('a')?.href).toBe(citation.source_url);
    expect(panel.querySelector('time[datetime="2026-10-26"]')).toBeTruthy();
    await click('收起财报拆解');
    expect(panel.hasAttribute('hidden')).toBe(true);
  });

  it.each(['POST', 'DELETE'] as const)('reconciles a committed %s with a lost response before repeating it', async (lostMethod) => {
    vi.useFakeTimers();
    let exists = lostMethod === 'DELETE';
    let loseResponse = true;
    const receipts = new Set<string>();
    const methodKeys: string[] = [];
    await mount(async (path, init) => {
      if (path === '/api/copilot/brief/eod') return json(brief);
      if (path.includes('/symbols/search?')) return json({ items: [etf], source: 'catalog_cache', as_of: brief.generated_at });
      if (!init?.method) return json({ items: exists ? [watchItem(etf)] : [], as_of: brief.generated_at });
      const method = init.method;
      const key = new Headers(init.headers).get('Idempotency-Key')!;
      if (method === lostMethod) methodKeys.push(key);
      if (!receipts.has(key)) {
        receipts.add(key);
        exists = method === 'POST';
      }
      if (method === lostMethod && loseResponse) {
        loseResponse = false;
        throw new TypeError('网络中断');
      }
      return method === 'POST' ? json(watchItem(etf), 201) : json({ deleted: true, symbol: etf.symbol });
    });
    await click('我的自选与持仓');
    await type('#symbol-query', '159915');
    await act(async () => vi.advanceTimersByTimeAsync(180));
    const add = '添加创业板 ETF';
    const remove = '移除创业板 ETF';
    await click(lostMethod === 'POST' ? add : remove);
    expect(host.querySelector('[role="alert"]')?.textContent).toContain('网络中断');
    await click('刷新行情');
    await click(lostMethod === 'POST' ? remove : add);
    await click(lostMethod === 'POST' ? add : remove);
    expect(methodKeys[0]).toBeTruthy();
    expect(methodKeys[1]).toBeTruthy();
    expect(methodKeys[0]).not.toBe(methodKeys[1]);
    expect(exists).toBe(lostMethod === 'POST');
    expect(host.querySelector('.cp-watchlist')?.textContent?.includes(etf.symbol)).toBe(exists);
  });

  it('ignores a late financial response after switching symbols and displays NO_EVIDENCE without fabricated metrics', async () => {
    let resolveOld!: (response: Response) => void;
    let oldSignal: AbortSignal | null | undefined;
    await mount(async (path, init) => {
      if (path === '/api/copilot/brief/eod') return json(brief);
      if (path === '/api/copilot/watchlist') return json({ items: [watchItem(stock), watchItem(etf)], as_of: brief.generated_at });
      if (path.includes('/market/bars/')) return json({ bars: [], as_of: null });
      if (path.includes(stock.symbol)) {
        oldSignal = init?.signal;
        return new Promise((resolve) => { resolveOld = resolve; });
      }
      return json({
        ...breakdown, symbol: etf.symbol, name: etf.name, status: 'NO_EVIDENCE', summary: '当前未找到可核对的财报。',
        beats: [], risks: [], metrics: [], citations: [],
      });
    });
    await click('我的自选与持仓');
    await click(stock.name + stock.symbol + ' · A 股');
    await click('财报白话拆解');
    expect(host.querySelector('#financial-breakdown')?.textContent).toContain('正在读取财报');
    await click(etf.name + etf.symbol + ' · ETF');
    expect(oldSignal?.aborted).toBe(true);
    await click('财报白话拆解');
    await act(async () => resolveOld(json(breakdown)));
    const panel = host.querySelector('#financial-breakdown')!;
    expect(panel.textContent).toContain('暂无足够的公开财报证据');
    expect(panel.textContent).toContain('暂无可用的财务指标');
    expect(panel.textContent).toContain(RESEARCH_DISCLAIMER);
    expect(panel.textContent).not.toContain(breakdown.summary);
    expect(panel.querySelector('table')).toBeNull();
  });

  it('streams progress, tool evidence, partial tokens, replacements, compliant cards and follow-up sessions', async () => {
    let producer!: ReadableStreamDefaultController<Uint8Array>;
    const stream = () => new Response(new ReadableStream<Uint8Array>({
      start(controller) { producer = controller; },
    }), { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } });
    const transport = vi.fn(async (path: string, _options?: RequestInit) =>
      path === '/api/copilot/brief/eod' ? json(brief) : path.endsWith('/stream') ? stream() : json({items:[]}));
    await mount(transport);

    const encoder = new TextEncoder();
    async function emit(name: string, data: object) {
      const bytes = encoder.encode('event: ' + name + '\r\ndata: ' + JSON.stringify(data) + '\r\n\r\n');
      await act(async () => {
        // Deliberately split UTF-8 characters, field names, and CRLF delimiters.
        for (const byte of bytes) producer.enqueue(Uint8Array.of(byte));
      });
    }

    await click(brief.prompt_chips[0]);
    const request = transport.mock.calls.find(([path]) => path.endsWith('/chat/stream'))!;
    expect(request[0]).toBe('/api/copilot/chat/stream');
    expect(request[1]?.method).toBe('POST');
    expect(new Headers(request[1]?.headers).get('Accept')).toBe('text/event-stream');
    expect(JSON.parse(request[1]?.body as string)).toEqual({ message: brief.prompt_chips[0], symbol: null });
    await emit('agent_start', { run_id: 'one', session_id: 'session-1' });
    await click('个股深度研究');
    expect(request[1]?.signal?.aborted).toBe(false);
    await click('投研搭子');
    await emit('tool_start', { tool_call_id: '21', tool_name: 'get_financial_metrics', label: '正在查询财报…', args: { symbol: stock.symbol } });
    expect(host.querySelector('.cp-progress')?.textContent).toBe('正在查询财报…');
    expect(host.textContent).not.toContain('get_financial_metrics');
    await emit('tool_end', {
      tool_call_id: '21', tool_name: 'get_financial_metrics', status: 'ok', duration_ms: 85,
      source: 'postgresql_cache', as_of: '2026-09-30',
    });
    await emit('tool_end', {
      tool_call_id: '22', tool_name: 'search_announcements', status: 'ok', duration_ms: 42,
      source: 'postgresql_rag', as_of: '2026-10-26',
    });
    expect(host.querySelector('.cp-steps summary')?.textContent).toContain('已核对 2 项公开资料');
    expect(host.querySelector('[aria-label="查询来源"]')?.textContent).toContain('历史行情 · 2026-09-30');
    expect(host.querySelector('[aria-label="查询来源"]')?.textContent).toContain('公开公告与资讯 · 2026-10-26');
    expect(host.textContent).not.toContain('postgresql_rag');
    expect(host.textContent).not.toContain('postgresql_cache');
    await emit('token', { delta: '临时**加粗**文字' });
    await emit('token', { delta: '继续流出' });
    const answer = host.querySelector('.cp-answer')!;
    expect(answer.querySelector('.cp-stream-text strong')?.textContent).toBe('加粗');
    expect(answer.querySelector('.cp-stream-text')?.textContent).toBe('临时加粗文字继续流出');
    await emit('replace', { reason: 'compliance_guardrail', content: '已切换到有来源的历史事实。' });
    expect(host.querySelector('.cp-answer')).toBe(answer);
    expect(answer.textContent).not.toContain('临时文字');
    await emit('token', { delta: '迟到片段' });
    expect(answer.textContent).not.toContain('迟到片段');
    await emit('card', {
      citations: [citation, { ...citation, source_url: '/api/copilot/market/bars/600519.SH?days=30' }],
      follow_ups: ['查一下现金流'], disclaimer: RESEARCH_DISCLAIMER,
    });
    expect(answer.querySelector('.cp-facts')).toBeNull();
    expect(answer.textContent).toContain('已切换到有来源的历史事实。');
    expect(answer.textContent).toContain(RESEARCH_DISCLAIMER);
    expect(answer.querySelector('a')?.href).toBe(citation.source_url);
    expect(answer.querySelectorAll('a')[1]?.href).toBe(window.location.origin + '/api/copilot/market/bars/600519.SH?days=30');
    expect(button('查一下现金流').disabled).toBe(true);

    await emit('done', { run_id: 'one', evidence_count: 2, compliance_triggered: true, duration_ms: 1820 });
    expect(answer.querySelector('.cp-progress')).toBeNull();
    expect(button('查一下现金流').disabled).toBe(false);
    await click('查一下现金流');
    expect(JSON.parse(transport.mock.calls.filter(([path]) => path.endsWith('/chat/stream'))[1][1]?.body as string)).toEqual({
      message: '查一下现金流', symbol: null, session_id: 'session-1',
    });
    await act(async () => producer.close());
    expect(host.querySelector('.cp-turn:last-child [role="alert"]')?.textContent).toContain('对话事件流在运行结束前断开');
    await type('#copilot-question', '继续提问');
    expect(button('发送').disabled).toBe(false);
  });
});

describe('主聊研究回执', () => {
  const base = { headline: '研究', disclaimer: '', facts: [], citations: [], follow_ups: [] };
  const pending = { task_id: 'task', symbol: '300750.SZ', status: 'pending' };
  const terminal = {
    ...pending,
    status: 'succeeded',
    report_id: 'report',
    plan_id: 'p',
    plan_version: 2,
    progress: 100,
    stage: 'succeeded',
    supplement_version: 0,
  };
  const done = { ...pending, status: 'succeeded', report_id: 'report', summary: '终态摘要' };
  function history(research: object, callback = false) {
    return json({
      items: [
        { seq: 1, turn_id: 'one', entry_type: 'user_message', content: '研究宁德时代' },
        { seq: 2, turn_id: 'one', entry_type: 'assistant_final', content: '已收到', card: { ...base, research } },
        ...(callback
          ? [
              {
                seq: 3,
                turn_id: 'research_callback:task',
                entry_type: 'assistant_final',
                content: '结束',
                card: { research: done },
              },
            ]
          : []),
      ],
    });
  }
  it('restores a single terminal card and opens its report', async () => {
    await mount(async (path) =>
      path.endsWith('/messages') ? history(pending, true) : path.endsWith('/eod') ? json(brief) : json({ items: [] }),
    );
    expect(host.textContent).toContain('研究宁德时代');
    expect(host.textContent).toContain('终态摘要');
    expect(host.querySelectorAll('[aria-label="个股研究"]')).toHaveLength(1);
    expect(host.textContent).not.toContain('停止研究');
    expect(host.querySelectorAll('.sr-notice')).toHaveLength(0);
  });
  it('updates immediately from monitor and reconciles callback in single channel', async () => {
    vi.useFakeTimers();
    let delivered = false;
    await mount(async (path) =>
      path.endsWith('/messages')
        ? history(pending, delivered)
        : path.endsWith('/eod')
          ? json(brief)
          : path === '/api/copilot/research/tasks/task'
            ? (delivered = true, json(terminal))
            : json({ items: [] }),
    );
    expect(button('停止研究')).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(button('打开报告')).toBeTruthy();
    expect(host.textContent).toContain('已完成');
    expect(host.textContent).toContain('终态摘要');
    expect(host.querySelectorAll('[aria-label="个股研究"]')).toHaveLength(1);
    expect(host.querySelectorAll('.sr-notice')).toHaveLength(0);
  });
  it.each(['cancelled', 'running', 'succeeded'])('uses server cancellation state %s', async (status) => {
    await mount(async (path) =>
      path.endsWith('/messages')
        ? history(pending)
        : path.endsWith('/eod')
          ? json(brief)
          : path.endsWith('/cancel')
            ? json({ status, cancel_requested_at: status === 'running' ? 'now' : null })
            : json({ items: [] }),
    );
    await click('停止研究');
    expect(host.textContent).toContain(
      status === 'running' ? '正在停止中' : status === 'cancelled' ? '已停止' : '已完成',
    );
    if (status !== 'running') expect(host.textContent).not.toContain('正在停止中');
  });
  it('starts a needs_confirmation card via /research/start and monitors its task', async () => {
    vi.useFakeTimers();
    let finished = false;
    const draft = { symbol: '300750.SZ', status: 'needs_confirmation', depth: 'quick', questions: ['海外风险'] };
    await mount(async (path, init) => {
      if (path.endsWith('/messages')) return history(draft);
      if (path.endsWith('/eod')) return json(brief);
      if (path.endsWith('/research/start')) {
        expect(JSON.parse(String(init?.body))).toMatchObject({ symbol: '300750.SZ', depth: 'quick', questions: ['海外风险'] });
        return json({ task_id: 'task' });
      }
      if (path === '/api/copilot/research/tasks/task') return json(finished ? terminal : pending);
      return json({ items: [] });
    });
    await click('确认并启动');
    expect(button('停止研究')).toBeTruthy();
    finished = true;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(button('打开报告')).toBeTruthy();
    expect(host.textContent).not.toContain('确认并启动');
  });
  it('keeps chapter and report-only links on their own turns', async () => {
    const items = [done, { ...done, section: 'key_findings' }, { report_id: 'other' }].map((research, i) => ({
      seq: i + 1,
      turn_id: String(i),
      entry_type: 'assistant_final',
      content: '回答',
      card: { ...base, research },
    }));
    await mount(async (path) => (path.endsWith('/messages') ? json({ items }) : json(brief)));
    const turns = host.querySelectorAll('.cp-turn');
    expect(turns[0].textContent).toContain('打开报告');
    expect(turns[1].textContent).toContain('打开核心发现与已核实事实');
    expect(turns[2].textContent).toContain('打开报告');
  });
  it('does not restore an in-flight user message before agent_start', async () => {
    vi.useFakeTimers();
    let sending = false;
    await mount(async (path) => {
      if (path.endsWith('/messages')) {
        const data = await history(pending).json();
        if (sending)
          data.items.push({ seq: 3, entry_type: 'user_message', turn_id: 'new', content: brief.prompt_chips[0] });
        return json(data);
      }
      if (path.endsWith('/eod')) return json(brief);
      if (path.endsWith('/stream')) {
        sending = true;
        return new Response(new ReadableStream(), { headers: { 'Content-Type': 'text/event-stream' } });
      }
      if (path === '/api/copilot/research/tasks/task') return json(terminal);
      return json({ items: [] });
    });
    await click(brief.prompt_chips[0]);
    expect(sending).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3200);
    });
    expect(button('打开报告')).toBeTruthy();
    expect(host.querySelectorAll('.cp-turn')).toHaveLength(2);
  });
});

it('向上合并跨页轮次并只取消当前主聊',async()=>{
 const requests:string[]=[]
 let stream!:ReadableStreamDefaultController<Uint8Array>
 await mount(async path=>{
   requests.push(path)
   if(path.endsWith('/eod'))return json(brief)
   if(path.includes('before_seq=2'))return json({items:[{seq:1,turn_id:'a',entry_type:'user_message',content:'更早的问题'}]})
   if(path.endsWith('/messages'))return json({next_before_seq:2,items:[{seq:2,turn_id:'a',entry_type:'assistant_final',content:'此前的回答'}]})
   if(path.endsWith('/stream'))return new Response(new ReadableStream({start(c){stream=c}}),{headers:{'Content-Type':'text/event-stream'}})
   return json({})
 })
 const original=host.querySelector('.cp-turn')
 await click('加载更早对话')
 expect(host.querySelector('.cp-turn')).toBe(original)
 expect(host.querySelectorAll('.cp-turn')).toHaveLength(1)
 expect(host.textContent).toContain('更早的问题')
 await click(brief.prompt_chips[0])
 await act(async()=>stream.enqueue(new TextEncoder().encode('event: agent_start\ndata: {"run_id":"abc","session_id":"main"}\n\n')))
 await click('停止生成')
 expect(requests).toContain('/api/copilot/chat/cancel/abc')
 await act(async()=>stream.close())
})

it('切回主聊时将新轮次放在历史之后',async()=>{
 let latest=false
 await mount(async path=>{
   if(path.endsWith('/eod'))return json(brief)
   if(!path.endsWith('/messages'))return json({items:[]})
   return json({items:(latest?['旧回答','新回答']:['旧回答']).map((content,i)=>({
     seq:i+1,turn_id:String(i),entry_type:'assistant_final',content
   }))})
 })
 await click('个人中心')
 latest=true
 await click('投研搭子')
 const turns=host.querySelectorAll('.cp-turn')
 expect(turns[0].textContent).toContain('旧回答')
 expect(turns[1].textContent).toContain('新回答')
})

it('停止生成重试立即清除旧错误',async()=>{
 let stream!:ReadableStreamDefaultController<Uint8Array>
 let tries=0
 await mount(async path=>{
   if(path.endsWith('/eod'))return json(brief)
   if(path.endsWith('/stream'))return new Response(new ReadableStream({start(c){stream=c}}),{headers:{'Content-Type':'text/event-stream'}})
   if(path.includes('/cancel/') && ++tries===1)return new Response('',{status:503})
   return json({items:[]})
 })
 await click(brief.prompt_chips[0])
 await act(async()=>stream.enqueue(new TextEncoder().encode('event: agent_start\ndata: {"run_id":"abc","session_id":"main"}\n\n')))
 await click('停止生成')
 expect(host.textContent).toContain('停止失败')
 await click('停止生成')
 expect(host.textContent).not.toContain('停止失败')
 await act(async()=>stream.close())
})

it('接受仅含引用和免责声明的卡片', () => {
  const card = { citations: [citation], disclaimer: '说明' };
  expect(parseChatEvent('card', JSON.stringify(card))?.data).toEqual(card);
  expect(() => parseChatEvent('card', JSON.stringify({ ...card, follow_ups: 1 }))).toThrow();
});

async function startChat(conflict?: string) {
  const calls: string[] = [];
  const streams: ReadableStreamDefaultController<Uint8Array>[] = [];
  const encoder = new TextEncoder();
  const frame = (event: string, data: object) => encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  await mount(async (path, init) => {
    if (path.endsWith('/eod')) return json(brief);
    if (path.includes('/cancel/')) calls.push('cancel:' + path.split('/').at(-1));
    if (!path.endsWith('/stream')) return json({ items: [] });
    const body = JSON.parse(String(init?.body));
    calls.push(body.message);
    if (streams.length && body.session_id !== 'main') throw new Error('会话变化');
    if (streams.length && conflict) {
      const code = conflict;
      conflict = undefined;
      return json({ error: { code, message: 'busy' } }, 409);
    }
    return new Response(new ReadableStream({ start(controller) {
      streams.push(controller);
      controller.enqueue(frame('agent_start', { run_id: String(streams.length), session_id: 'main' }));
    } }), { headers: { 'Content-Type': 'text/event-stream' } });
  });
  await click(brief.prompt_chips[0]);
  return {
    calls,
    async submit(text: string, action = '加入排队') {
      await type('#copilot-question', text);
      await click(action);
    },
    async finish() {
      await act(async () => {
        const stream = streams.at(-1)!;
        stream.enqueue(frame('done', { run_id: String(streams.length), duration_ms: 1,
          compliance_triggered: false, evidence_count: 0 }));
        stream.close();
      });
    },
  };
}

it('逐条移除后按排队顺序续发，保留正在输入的草稿', async () => {
  const chat = await startChat();
  await chat.submit('第二');
  await chat.submit('移除我');
  await chat.submit('第三');
  await click('移除第2条');
  await type('#copilot-question', '草稿');
  expect(chat.calls).toHaveLength(1);
  await chat.finish();
  expect(chat.calls).toEqual([brief.prompt_chips[0], '第二']);
  await chat.finish();
  expect(chat.calls.at(-1)).toBe('第三');
  await chat.finish();
  expect(host.querySelector<HTMLTextAreaElement>('#copilot-question')?.value).toBe('草稿');
});

it.each(['RUN_IN_PROGRESS', 'SESSION_BUSY'])('打断等待旧流结束并从 %s 恢复', async code => {
  const chat = await startChat(code);
  await chat.submit('旧队列');
  await chat.submit('插话', '打断并发送');
  expect(chat.calls).toEqual([brief.prompt_chips[0], 'cancel:1']);
  await chat.finish();
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 220)); });
  expect(chat.calls).toEqual([brief.prompt_chips[0], 'cancel:1', '插话', '插话']);
  await chat.finish();
  expect(chat.calls).toHaveLength(4);
  expect(host.textContent).not.toContain('回答未完成');
});

it('停止生成清空待发消息', async () => {
  const chat = await startChat();
  await chat.submit('不应发送');
  await click('停止生成');
  await chat.finish();
  expect(chat.calls).toEqual([brief.prompt_chips[0], 'cancel:1']);
  expect(host.textContent).not.toContain('不应发送');
});

it('队列满时保留输入，移除后可再次加入', async () => {
  const chat = await startChat();
  for (let i = 0; i < 5; i++) await chat.submit(String(i));
  await type('#copilot-question', '第六条');
  expect(button('加入排队').disabled).toBe(true);
  await click('移除第1条');
  expect(button('加入排队').disabled).toBe(false);
  await click('加入排队');
  expect(host.querySelector('.cp-queue')?.textContent).toContain('第六条');
  await click('停止生成');
  await chat.finish();
});
