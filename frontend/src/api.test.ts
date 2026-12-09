import { describe, expect, it, vi } from 'vitest';
import { createApi, createIdempotencyKeys } from './api';
import { makeMarkers } from './charts';
import type { ResearchEvent, RiskDebateEvent } from './contract';
import { createDemoTransport } from './demo';

const json = (data: unknown, status = 200) => Response.json(data, { status, headers: { 'X-Request-Id': 'req-1' } });
const dates = { start_date: '2026-09-01', end_date: '2026-09-24' };

describe('HTTP contract', () => {
  it('sends idempotency headers only on contracted writes and retains response IDs', async () => {
    const transport = vi.fn(async (_path: string, _init?: RequestInit) =>
      json({ cash: '100000.001000000001' }));
    const api = createApi(transport);
    await api.sync({ ...dates, symbols: ['510300.SH'] }, 'sync-key');
    await api.promote('a/b', { version_id: 'v1', initial_cash: '100000.00' }, 'promote-key');
    await api.runEod('p/1', { as_of_date: dates.end_date }, 'eod-key');
    await api.backtest('a/b', { ...dates, version_id: 'v1', initial_cash: '100000.00' });
    const result = await api.dashboard('p/1');
    expect(transport.mock.calls.slice(0, 4).map(([path, init]) => [
      path, new Headers(init?.headers).get('Idempotency-Key'), JSON.parse(String(init?.body)),
    ])).toEqual([
      ['/api/v1/market/sync', 'sync-key', { ...dates, symbols: ['510300.SH'] }],
      ['/api/v1/strategies/a%2Fb/promote', 'promote-key', { version_id: 'v1', initial_cash: '100000.00' }],
      ['/api/v1/paper/portfolios/p%2F1/run-eod', 'eod-key', { as_of_date: dates.end_date }],
      ['/api/v1/strategies/a%2Fb/backtest', null, { ...dates, version_id: 'v1', initial_cash: '100000.00' }],
    ]);
    expect(result).toEqual({ data: { cash: '100000.001000000001' }, requestId: 'req-1' });
  });

  it('preserves the complete error envelope and request ID', async () => {
    const body = { code: 'GATE_NOT_PASSED', message: '未通过门禁', details: [{ reason: 'oos' }, 'robustness'] };
    const api = createApi(async () => json(body, 409));
    await expect(api.promote('s1', { version_id: 'v1', initial_cash: '100000.00' }, 'key'))
      .rejects.toMatchObject({ body, status: 409, requestId: 'req-1' });
  });

  it('encodes the required market query names and preserves nullable fields', async () => {
    const transport = vi.fn(async (_path: string) => json({ bars: [{ volume: null, close: '4.200' }] }));
    const result = await createApi(transport).bars({ symbol: '510300.SH', ...dates, adjust: 'raw' });
    const url = new URL(transport.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/market/bars');
    expect(Object.fromEntries(url.searchParams)).toEqual({ symbol: '510300.SH', ...dates, adjust: 'raw' });
    expect(result.data.bars[0]).toEqual({ volume: null, close: '4.200' });
  });

  it('reuses a key for retries without sharing across request scopes or payloads', () => {
    const keys = createIdempotencyKeys();
    const body = { as_of_date: dates.end_date };
    const first = keys.for('account-a', body);
    expect(keys.for('account-a', { ...body })).toBe(first);
    expect(keys.for('account-b', body)).not.toBe(first);
    expect(keys.for('account-a', { as_of_date: dates.start_date })).not.toBe(first);
    keys.complete('account-a', body);
    expect(keys.for('account-a', body)).not.toBe(first);
  });

  it('encodes Phase 2 queries, debate writes and overlay opt-in for settlement', async () => {
    const transport = vi.fn(async (_path: string, _init?: RequestInit) => json({ exposure_scale: '0.60000000' }));
    const api = createApi(transport);
    await api.factorsCatalog();
    await api.factorsCatalog('rolling');
    await api.marketAnomalies({ symbols: '510300.SH,518880.SH', as_of_date: dates.end_date, portfolio_id: 'p/1' });
    await api.researchMemory({ sota_only: false, limit: 5 });
    await api.latestRiskOverlay({ symbol: '510300.SH', as_of_date: dates.end_date });
    await api.paperReviews('p/1', 3);
    const body = { symbols: ['510300.SH'], as_of_date: dates.end_date, portfolio_id: 'p/1', horizon_days: 2 };
    await api.startRiskDebate(body, 'debate-key');
    await api.runEod('p/1', { as_of_date: dates.end_date, apply_risk_overlay: true }, 'overlay-key');
    expect(transport.mock.calls.map(([path]) => path)).toEqual([
      '/api/v1/factors/catalog',
      '/api/v1/factors/catalog?family=rolling',
      '/api/v1/market/anomalies?symbols=510300.SH%2C518880.SH&as_of_date=2026-09-24&portfolio_id=p%2F1',
      '/api/v1/research/memory?sota_only=false&limit=5',
      '/api/v1/risk/overlays/latest?symbol=510300.SH&as_of_date=2026-09-24',
      '/api/v1/paper/portfolios/p%2F1/reviews?limit=3',
      '/api/v1/risk/debates',
      '/api/v1/paper/portfolios/p%2F1/run-eod',
    ]);
    expect(transport.mock.calls.slice(6).map(([, init]) => [
      init?.method, new Headers(init?.headers).get('Idempotency-Key'), JSON.parse(String(init?.body)),
    ])).toEqual([
      ['POST', 'debate-key', body],
      ['POST', 'overlay-key', { as_of_date: dates.end_date, apply_risk_overlay: true }],
    ]);
  });
});

const researchData: ResearchEvent['data'] = {
  event_id: 'e1', run_id: 'r1', node: 'Strategist', iteration: 1, timestamp: '2026-12-08T07:00:00Z',
  summary: '研发进行中', payload: {}, token_usage: { prompt_tokens: 5, completion_tokens: 2, total_tokens: 7 },
  estimated_cost_usd: '0.000120',
};

const riskData: RiskDebateEvent['data'] = {
  event_id: 'e1', debate_id: 'd/1', role: 'MacroSentimentAnalyst', timestamp: researchData.timestamp,
  summary: '已取得公告', evidence_ids: ['ev-1'], payload: {}, token_usage: researchData.token_usage,
  estimated_cost_usd: '0.000812345678',
};

function sse(text: string, close = true) {
  const bytes = new TextEncoder().encode(text);
  const cancel = vi.fn();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < bytes.length; i++) controller.enqueue(bytes.subarray(i, i + 1));
      if (close) controller.close();
    },
    cancel,
  });
  return { cancel, response: new Response(body, { headers: { 'Content-Type': 'text/event-stream; charset=utf-8', 'X-Request-Id': 'sse-1' } }) };
}

describe('SSE contract', () => {
  it('handles split UTF-8 and CRLF, multiline JSON, comments, duplicate IDs and terminal cancellation', async () => {
    const multiline = JSON.stringify(researchData).replace(',"run_id"', ',\r\ndata: "run_id"');
    const first = 'event: node_started\r\ndata: ' + multiline + '\r\n\r\n';
    const terminal = 'event: run_completed\ndata: ' + JSON.stringify({ ...researchData, event_id: 'e2' }) + '\n\n';
    const { cancel, response } = sse(': keepalive\r\n\r\n' + first + first + terminal, false);
    const transport = vi.fn(async (_path: string, _init?: RequestInit) => response);
    const onEvent = vi.fn();
    await expect(createApi(transport).stream('r1', onEvent)).resolves.toEqual({ requestId: 'sse-1' });
    expect(transport.mock.calls[0][0]).toBe('/api/v1/research/runs/r1/stream');
    expect(new Headers(transport.mock.calls[0][1]?.headers).get('Accept')).toBe('text/event-stream');
    expect(onEvent.mock.calls.map(([event]) => event.event)).toEqual(['node_started', 'run_completed']);
    expect(onEvent.mock.calls[0][0].data).toEqual(researchData);
    expect(cancel).toHaveBeenCalledOnce();
  });

  it('handles a run_failed terminal event with bare CR separators', async () => {
    const { response } = sse('event: run_failed\rdata: ' + JSON.stringify(researchData) + '\r\r', false);
    const onEvent = vi.fn();
    await createApi(async () => response).stream('r1', onEvent);
    expect(onEvent).toHaveBeenCalledExactlyOnceWith({ event: 'run_failed', data: researchData });
  });

  it('surfaces an interrupted stream with its request ID', async () => {
    const { response } = sse('event: node_started\ndata: ' + JSON.stringify(researchData) + '\n\n');
    await expect(createApi(async () => response).stream('r1', vi.fn())).rejects.toMatchObject({
      body: { code: 'INVALID_EVENT_STREAM' }, requestId: 'sse-1',
    });
  });

  it('rejects an event from another run', async () => {
    const { response } = sse('event: run_completed\ndata: ' + JSON.stringify(researchData) + '\n\n');
    const onEvent = vi.fn();
    await expect(createApi(async () => response).stream('r2', onEvent)).rejects.toMatchObject({
      body: { code: 'INVALID_EVENT_STREAM' },
    });
    expect(onEvent).not.toHaveBeenCalled();
  });

  it.each(['debate_completed', 'debate_failed'] as const)('stops on %s and preserves risk evidence IDs and cost', async (terminal) => {
    const first = 'event: evidence_fetched\r\ndata: ' + JSON.stringify(riskData) + '\r\n\r\n';
    const lastData = { ...riskData, event_id: 'e2' };
    const { response, cancel } = sse(first + first + 'event: ' + terminal + '\ndata: ' + JSON.stringify(lastData) + '\n\n', false);
    const transport = vi.fn(async (_path: string, _init?: RequestInit) => response);
    const onEvent = vi.fn();
    const signal = new AbortController().signal;
    await expect(createApi(transport).streamRiskDebate('d/1', onEvent, signal)).resolves.toEqual({ requestId: 'sse-1' });
    expect(transport).toHaveBeenCalledWith('/api/v1/risk/debates/d%2F1/stream', { signal, headers: { Accept: 'text/event-stream' } });
    expect(onEvent.mock.calls).toEqual([[{ event: 'evidence_fetched', data: riskData }], [{ event: terminal, data: lastData }]]);
    expect(cancel).toHaveBeenCalledOnce();
  });

  it('delivers a system evidence event with a null role before successful completion', async () => {
    const evidence = { ...riskData, role: null };
    const completed = { ...riskData, event_id: 'e2' };
    const { response } = sse('event: evidence_fetched\ndata: ' + JSON.stringify(evidence) + '\n\n' +
      'event: debate_completed\ndata: ' + JSON.stringify(completed) + '\n\n', false);
    const onEvent = vi.fn();
    await expect(createApi(async () => response).streamRiskDebate('d/1', onEvent)).resolves.toEqual({ requestId: 'sse-1' });
    expect(onEvent.mock.calls).toEqual([
      [{ event: 'evidence_fetched', data: evidence }],
      [{ event: 'debate_completed', data: completed }],
    ]);
  });

  it('delivers an early debate failure with a null role and closes the stream', async () => {
    const failed = { ...riskData, role: null, evidence_ids: [], summary: '引证来源不可用' };
    const { response, cancel } = sse('event: debate_failed\ndata: ' + JSON.stringify(failed) + '\n\n', false);
    const onEvent = vi.fn();
    await createApi(async () => response).streamRiskDebate('d/1', onEvent);
    expect(onEvent).toHaveBeenCalledExactlyOnceWith({ event: 'debate_failed', data: failed });
    expect(cancel).toHaveBeenCalledOnce();
  });

  it('rejects an event for the wrong debate and preserves a missing-debate error envelope', async () => {
    const { response } = sse('event: debate_completed\ndata: ' + JSON.stringify(riskData) + '\n\n');
    const onEvent = vi.fn();
    await expect(createApi(async () => response).streamRiskDebate('other', onEvent))
      .rejects.toMatchObject({ body: { code: 'INVALID_EVENT_STREAM' }, requestId: 'sse-1' });
    expect(onEvent).not.toHaveBeenCalled();
    const api = createApi(createDemoTransport());
    await expect(api.streamRiskDebate('other', onEvent)).rejects.toMatchObject({
      status: 404, body: { code: 'DEBATE_NOT_FOUND', details: [] }, requestId: expect.stringMatching(/^demo-request-/),
    });
  });
});

describe('contract demo smoke', () => {
  it('streams research through the HTTP client and resolves a report with all marker types', async () => {
    const api = createApi(createDemoTransport());
    const { data: run } = await api.research({ prompt: 'ETF', universe: ['510300.SH'], max_iterations: 1 });
    const events: ResearchEvent[] = [];
    await api.stream(run.run_id, (event) => events.push(event));
    expect(events.map(({ event }) => event)).toEqual([
      'node_started', 'tool_called', 'sandbox_result', 'backtest_completed', 'run_completed',
    ]);
    const { data: strategy } = await api.strategy(String(events.at(-1)?.data.payload.strategy_id));
    const report = strategy.latest_report!;
    expect(report.walk_forward?.folds).toHaveLength(3);
    expect(report.robustness?.perturbations.map(({ delta_pct }) => delta_pct)).toEqual([-10, 10]);
    const markers = makeMarkers(report.equity_curve.map(({ trade_date }) => trade_date), report.trades);
    expect(markers.map(({ text }) => text)).toEqual(['B', 'R', 'S']);
  });

  it('exercises gate failure, idempotent promotion and settlement, and position DTOs', async () => {
    const api = createApi(createDemoTransport());
    const { data: { items } } = await api.strategies();
    const verified = items.find((item) => item.status === 'VERIFIED')!;
    const failed = items.find((item) => item.status === 'GATE_FAILED')!;
    await expect(api.promote(failed.strategy_id, { version_id: failed.latest_version_id, initial_cash: '100000.00' }, 'failed'))
      .rejects.toMatchObject({ body: { code: 'GATE_NOT_PASSED', details: [expect.any(String)] } });
    const body = { version_id: verified.latest_version_id, initial_cash: '100000.00' };
    const { data: promoted } = await api.promote(verified.strategy_id, body, 'promote');
    expect((await api.promote(verified.strategy_id, body, 'promote')).data).toEqual(promoted);
    await expect(api.promote(verified.strategy_id, { ...body, initial_cash: '1.00' }, 'promote'))
      .rejects.toMatchObject({ body: { code: 'IDEMPOTENCY_KEY_CONFLICT' } });
    const id = promoted.portfolio_id;
    const eod = { as_of_date: dates.end_date };
    const settled = await api.runEod(id, eod, 'eod');
    expect((await api.runEod(id, eod, 'eod')).data).toEqual(settled.data);
    const { data } = await api.dashboard(id);
    expect(data.positions[0]).toMatchObject({ available_qty: 0, frozen_qty: 1000 });
    expect(data.orders).toHaveLength(2);
    expect(data.nav_curve[0].equity).toBe(settled.data.snapshot.total_equity);
  });

  it('links a completed demo debate to cited evidence, an opt-in EOD receipt and review history', async () => {
    const transport = createDemoTransport();
    const api = createApi(transport);
    const body = { symbols: ['510300.SH'], as_of_date: '2026-09-23' };
    expect((await api.factorsCatalog('kbar')).data.items).toEqual([expect.objectContaining({ family: 'kbar' })]);
    expect((await api.marketAnomalies({ symbols: '510500.SH' })).data.items[0]).toMatchObject({ metric_value: '2.153901' });
    expect((await api.researchMemory({ sota_only: true })).data.items).toEqual([expect.objectContaining({ is_sota: true })]);
    const post = (key?: string) => transport('/api/v1/risk/debates', {
      method: 'POST', body: JSON.stringify(body), headers: key ? { 'Idempotency-Key': key } : {},
    });
    expect((await post()).status).toBe(400);
    expect((await post('risk-key')).status).toBe(202);
    const { data: debate } = await api.startRiskDebate(body, 'risk-key');
    await expect(api.startRiskDebate({ ...body, symbols: ['510500.SH'] }, 'risk-key')).rejects.toMatchObject({
      status: 409, body: { code: 'IDEMPOTENCY_KEY_CONFLICT' },
    });
    expect((await api.latestRiskOverlay()).data).toEqual({ overlay: null, evidence: [] });

    const events: RiskDebateEvent[] = [];
    vi.useFakeTimers();
    try {
      const stream = api.streamRiskDebate(debate.debate_id, (event) => events.push(event));
      await vi.runAllTimersAsync();
      await stream;
    } finally {
      vi.useRealTimers();
    }
    expect(new Set(events.filter(({ event }) => event === 'expert_opinion').map(({ data }) => data.role)).size).toBe(4);
    const evidenceEvents = events.filter(({ event }) => event === 'evidence_fetched');
    expect(evidenceEvents).toHaveLength(4);
    expect(evidenceEvents.every(({ data }) => data.role === null)).toBe(true);
    expect(events.at(-1)?.event).toBe('debate_completed');
    const { data: risk } = await api.latestRiskOverlay({ symbol: '510300.SH', as_of_date: dates.end_date });
    expect(risk.overlay).toMatchObject({ debate_id: debate.debate_id, exposure_scale: '0.600000' });
    expect(risk.overlay?.evidence_ids).toEqual(risk.evidence.map(({ evidence_id }) => evidence_id));
    expect(risk.evidence.some(({ url }) => Boolean(url))).toBe(true);

    const { data: portfolio } = await api.promote('demo-momentum', { version_id: 'demo-momentum-v1', initial_cash: '100000' }, 'promote');
    const id = portfolio.portfolio_id;
    const { data: disabled } = await api.runEod(id, { as_of_date: body.as_of_date }, 'default');
    expect(disabled.applied_overlay).toBeNull();
    const { data: enabled } = await api.runEod(id, { as_of_date: dates.end_date, apply_risk_overlay: true }, 'enabled');
    expect(enabled.applied_overlay).toEqual(risk.overlay);
    expect(enabled.attribution_summary).toMatchObject({ overlay_applied: true, commission_total: '5.000000' });
    expect((await api.paperReviews(id)).data.items).toEqual([enabled.attribution_summary, disabled.attribution_summary]);
    expect((await api.paperReviews(id, 1)).data.items).toEqual([enabled.attribution_summary]);
  });
});

describe('Phase 3 ML HTTP contract', () => {
  const body = {
    ...dates, start_date: '2024-01-02', name: 'ETF 模型', model_type: 'ridge' as const, universe: ['510300.SH', '510500.SH', '518880.SH'],
    max_weight: '0.400000000000000001',
  };

  it('serializes all five ML routes with keys only on train and promote', async () => {
    const transport = vi.fn(async (_path: string, _init?: RequestInit) => json({ status: 'TRAINED' }));
    const api = createApi(transport);
    await api.mlModels();
    await api.mlModel('ml/1');
    await expect(api.trainMlModel(body, 'train-key')).resolves.toMatchObject({ requestId: 'req-1' });
    await api.evaluateMlModel('ml/1');
    const promotion = { initial_cash: '100000.000000000001' };
    await api.promoteMlModel('ml/1', promotion, 'promote-key');
    expect(transport.mock.calls.map(([path, init]) => [
      path, init?.method ?? 'GET', new Headers(init?.headers).get('Idempotency-Key'), init?.body,
    ])).toEqual([
      ['/api/v1/ml/models', 'GET', null, undefined],
      ['/api/v1/ml/models/ml%2F1', 'GET', null, undefined],
      ['/api/v1/ml/models', 'POST', 'train-key', JSON.stringify(body)],
      ['/api/v1/ml/models/ml%2F1/evaluate', 'POST', null, '{}'],
      ['/api/v1/ml/models/ml%2F1/promote', 'POST', 'promote-key', JSON.stringify(promotion)],
    ]);
    for (const [, init] of transport.mock.calls.slice(2)) {
      expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
    }
  });

  it('preserves missing-model and Wave 2 server error envelopes', async () => {
    const missing = { code: 'ML_MODEL_NOT_FOUND', message: '模型不存在', details: [] };
    const unavailable = { code: 'INSUFFICIENT_MARKET_DATA', message: '样本不足', details: ['至少需要三段'] };
    const api = createApi(async (path) => path.endsWith('/evaluate') ? json(unavailable, 422) : json(missing, 404));
    await expect(api.mlModel('missing')).rejects.toMatchObject({ status: 404, requestId: 'req-1', body: missing });
    await expect(api.evaluateMlModel('ml-1')).rejects.toMatchObject({ status: 422, requestId: 'req-1', body: unavailable });
  });

  it('trains idempotently and walks through failed and successful promotion in demo', async () => {
    const transport = createDemoTransport();
    const api = createApi(transport);
    expect((await api.mlModels()).data.items.map((item) => item.model_type)).toEqual(['lightgbm', 'ridge']);
    await expect(api.trainMlModel(body, '')).rejects.toMatchObject({
      status: 400, body: { code: 'MISSING_IDEMPOTENCY_KEY' },
    });
    await expect(api.trainMlModel({ ...body, ...dates }, 'short-sample')).rejects.toMatchObject({
      status: 422, body: { code: 'INSUFFICIENT_MARKET_DATA' },
    });
    const { data: trained } = await api.trainMlModel({ ...body, min_score: 0.01 }, 'train');
    expect(trained.config.min_score).toBe('0.01');
    expect((await api.trainMlModel({ ...body, min_score: 0.01 }, 'train')).data).toEqual(trained);
    await expect(api.trainMlModel({ ...body, name: 'different' }, 'train')).rejects.toMatchObject({
      status: 409, body: { code: 'IDEMPOTENCY_KEY_CONFLICT' },
    });
    expect((await api.mlModel(trained.model_id)).data).toEqual(trained);
    expect((await api.evaluateMlModel('demo-ml-lightgbm')).data.status).toBe('GATE_FAILED');
    const cash = { initial_cash: '100000.00' };
    await expect(api.promoteMlModel('demo-ml-lightgbm', cash, 'failed')).rejects.toMatchObject({
      status: 422, body: { code: 'GATE_NOT_PASSED' },
    });
    expect((await api.evaluateMlModel(trained.model_id)).data.status).toBe('VERIFIED');
    await expect(api.promoteMlModel(trained.model_id, cash, '')).rejects.toMatchObject({
      status: 400, body: { code: 'MISSING_IDEMPOTENCY_KEY' },
    });
    const { data: receipt } = await api.promoteMlModel(trained.model_id, cash, 'promote-ml');
    expect((await api.promoteMlModel(trained.model_id, cash, 'promote-ml')).data).toEqual(receipt);
    await expect(api.promoteMlModel(trained.model_id, cash, 'another-key')).rejects.toMatchObject({
      status: 409, body: { code: 'ALREADY_ACTIVE' },
    });
    expect((await api.mlModel(trained.model_id)).data.status).toBe('PAPER_ACTIVE');
    expect((await api.portfolios()).data.items).toEqual([expect.objectContaining({ portfolio_id: receipt.portfolio_id })]);
    expect((await api.dashboard(receipt.portfolio_id)).data.cash).toBe(cash.initial_cash);
  });
});
