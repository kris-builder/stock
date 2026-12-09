import type { Transport } from './api';
import type {
  CreateMLModelRequest, MLModelDetail, MLModelSummary, MLPromoteResponse,
  AnomaliesResponse, AttributionReview, EvidenceRecord, FactorCatalogItem, LatestOverlayResponse,
  ResearchMemoryItem, RiskDebateEvent, RiskDebateRequest, RiskDebateRun, RiskOverlay,
  BacktestReport, Bar, Dashboard, EodResponse, Metrics, ResearchEvent, ResearchRequest, StrategyDetail, TradeRecord,
} from './contract';
import { etfs } from './universe';

const createdAt = '2026-12-08T07:00:00Z';
const benchmark = '510300.SH';
const factors: FactorCatalogItem[] = [
  { name: 'KMID', family: 'kbar', default_window: 1, min_warmup_days: 1,
    formula: '(close - open) / open', description: '相对开盘价的蜡烛实体幅度' },
  { name: 'ROC_20', family: 'rolling', default_window: 20, min_warmup_days: 21,
    formula: 'close / shift(close, 20) - 1', description: '20 日区间动量收益率' },
];

const memory: ResearchMemoryItem = {
  memory_id: 'demo-memory', run_id: 'demo-memory-run', strategy_id: 'demo-momentum', version_id: 'demo-momentum-v1',
  hypothesis: '双均线叠加低波过滤可以减轻宽基 ETF 回撤', reason: '降低震荡期的无效换手',
  concise_observation: '样本外夏普改善，参数扰动通过。',
  concise_knowledge: '在不同市况下对比双均线与低波过滤，再决定是否提高慢均线窗口。',
  metrics_vector: { oos_sharpe: '1.321901', oos_annualized_return: '0.1792', oos_excess_return: '0.0950',
    max_drawdown: '0.051719', win_rate: '0.54', turnover: '0.62', robustness_passed: true, gate_passed: true },
  is_sota: true, created_at: createdAt,
};

const anomalyThresholds = { pct_chg_abs: '0.02', volume_ratio: '1.8', drawdown_alert: '0.10' };
const dates = [
  '2026-09-01', '2026-09-02', '2026-09-03', '2026-09-04', '2026-09-07', '2026-09-08',
  '2026-09-09', '2026-09-10', '2026-09-11', '2026-09-14', '2026-09-15', '2026-09-16',
  '2026-09-17', '2026-09-18', '2026-09-21', '2026-09-22', '2026-09-23', '2026-09-24',
] as const;
const anomalies: AnomaliesResponse = {
  as_of_date: dates[17], thresholds: anomalyThresholds,
  items: [
    { symbol: '518880.SH', portfolio_id: null, trade_date: dates[17], anomaly_type: 'PRICE_SPIKE', severity: 'MEDIUM',
      metric_value: '0.025871', threshold: anomalyThresholds.pct_chg_abs, summary: '黄金 ETF 单日涨幅越过预警阈值。',
      suggested_prompt: '验证黄金 ETF 上涨后的趋势延续，并评估权重上限。' },
    { symbol: '159915.SZ', portfolio_id: null, trade_date: dates[17], anomaly_type: 'PRICE_DROP', severity: 'HIGH',
      metric_value: '-0.047381', threshold: anomalyThresholds.pct_chg_abs, summary: '创业板 ETF 单日下跌触发预警。',
      suggested_prompt: '检验创业板 ETF 急跌时低波动过滤能否减轻回撤。' },
    { symbol: '510500.SH', portfolio_id: null, trade_date: dates[17], anomaly_type: 'VOLUME_SURGE', severity: 'MEDIUM',
      metric_value: '2.153901', threshold: anomalyThresholds.volume_ratio, summary: '中证 500 ETF 成交量高于近 20 日均量。',
      suggested_prompt: '检查 510500.SH 的放量突破是否伴随有效趋势。' },
    { symbol: null, portfolio_id: 'demo-paper', trade_date: dates[17], anomaly_type: 'DRAWDOWN_ALERT', severity: 'HIGH',
      metric_value: '0.123579', threshold: anomalyThresholds.drawdown_alert, summary: '宽基轮动模拟账户触发回撤预警。',
      suggested_prompt: '回放模拟账户回撤区间，评估趋势退出与跨资产分散。' },
  ],
};
const candles = [
  ['4.205', '4.263', '4.167', '4.242'], ['4.241', '4.310', '4.223', '4.285'],
  ['4.278', '4.319', '4.231', '4.254'], ['4.262', '4.348', '4.248', '4.333'],
  ['4.345', '4.388', '4.324', '4.368'], ['4.365', '4.408', '4.322', '4.354'],
  ['4.350', '4.367', '4.263', '4.288'], ['4.280', '4.320', '4.238', '4.301'],
  ['4.304', '4.374', '4.276', '4.352'], ['4.340', '4.440', '4.332', '4.418'],
  ['4.412', '4.513', '4.392', '4.476'], ['4.479', '4.492', '4.402', '4.426'],
  ['4.416', '4.477', '4.385', '4.450'], ['4.443', '4.520', '4.420', '4.497'],
  ['4.494', '4.568', '4.476', '4.544'], ['4.551', '4.581', '4.493', '4.517'],
  ['4.515', '4.637', '4.490', '4.619'], ['4.615', '4.661', '4.568', '4.628'],
];
const bars: Bar[] = candles.map(([open, high, low, close], index) => ({
  trade_date: dates[index], open, high, low, close, is_suspended: false,
  volume: null, amount: null, pct_chg: null, upper_limit: null, lower_limit: null,
}));
const equity = [
  ['100000.00', '100000.00', '0.0000'], ['100330.00', '100120.00', '0.0000'],
  ['100081.00', '99981.00', '-0.0025'], ['101005.00', '100804.00', '0.0000'],
  ['101628.00', '101221.00', '0.0000'], ['101081.00', '101111.00', '-0.0054'],
  ['100464.00', '100692.00', '-0.0115'], ['100867.00', '100711.00', '-0.0075'],
  ['101942.00', '101330.00', '0.0000'], ['103403.00', '101895.00', '0.0000'],
  ['105680.00', '102400.00', '0.0000'], ['104672.00', '102270.00', '-0.0095'],
  ['105309.00', '102629.00', '-0.0035'], ['106909.00', '103091.00', '0.0000'],
  ['108632.00', '104543.00', '0.0000'], ['107384.00', '104212.00', '-0.0115'],
  ['109965.00', '104696.00', '0.0000'], ['110846.00', '104792.00', '0.0000'],
];
const buys: TradeRecord = {
  order_id: 'demo-buy', trade_date: dates[1], symbol: benchmark, side: 'BUY',
  requested_qty: 1000, filled_qty: 1000, price: '4.285', commission: '5.00',
  slippage: '2.14', status: 'FILLED', reject_reason: null,
};
const trades: TradeRecord[] = [
  buys,
  { ...buys, order_id: 'demo-rejected', trade_date: dates[7], side: 'SELL', filled_qty: 0, status: 'REJECTED',
    commission: '0.00', slippage: '0.00', price: '4.301', reject_reason: 'T_PLUS_1_FROZEN' },
  { ...buys, order_id: 'demo-sell', trade_date: dates[15], side: 'SELL', price: '4.517', slippage: '2.26' },
];

const metrics: Metrics = {
  total_return: '0.10846', annualized_return: '0.1536', benchmark_annualized_return: '0.0711',
  excess_annualized_return: '0.0825', sharpe_ratio: '1.34', max_drawdown: '-0.0115',
  max_underwater_days: 3, win_rate: '0.67', turnover_annualized: '0.42', total_trades: 2,
  total_commission: '10.00', ending_equity: '110846.00',
};
const report: BacktestReport = {
  report_id: 'demo-report', strategy_id: 'demo-momentum', version_id: 'demo-momentum-v1',
  status: 'VERIFIED', trials_count: 8, metrics,
  equity_curve: equity.map(([equity, benchmark_equity, drawdown], index) => ({
    trade_date: dates[index], equity, benchmark_equity, drawdown, cash: '95689.81',
  })),
  trades,
  monthly_returns: [
    { year: 2026, month: 7, return_pct: '0.0220' },
    { year: 2026, month: 8, return_pct: '-0.0090' },
    { year: 2026, month: 9, return_pct: '0.10846' },
  ],
  walk_forward: {
    folds: [
      { fold_index: 1, is_start: '2026-03-02', is_end: '2026-05-29', oos_start: '2026-06-01', oos_end: '2026-06-30', oos_sharpe: '1.20', oos_return: '0.0314', oos_max_drawdown: '-0.0431' },
      { fold_index: 2, is_start: '2026-04-01', is_end: '2026-06-30', oos_start: '2026-07-01', oos_end: '2026-07-31', oos_sharpe: '1.05', oos_return: '0.0220', oos_max_drawdown: '-0.0521' },
      { fold_index: 3, is_start: '2026-05-06', is_end: '2026-07-31', oos_start: '2026-08-03', oos_end: '2026-09-24', oos_sharpe: '1.38', oos_return: '0.0984', oos_max_drawdown: '-0.0394' },
    ],
    oos_metrics: { ...metrics, annualized_return: '0.1321', benchmark_annualized_return: '0.0660', excess_annualized_return: '0.0661', sharpe_ratio: '1.26' },
    regime_breakdown: [
      { regime: 'BULL', days: 47, return_pct: '0.1248', max_drawdown: '-0.0231' },
      { regime: 'BEAR', days: 18, return_pct: '-0.0110', max_drawdown: '-0.0420' },
      { regime: 'SIDEWAYS', days: 25, return_pct: '0.0204', max_drawdown: '-0.0168' },
    ],
  },
  robustness: {
    passed: true, baseline_sharpe: '1.26',
    perturbations: [
      { param: 'lookback', delta_pct: -10, perturbed_value: '18', oos_sharpe: '1.19', oos_return: '0.1099', sharpe_drop_pct: '5.56' },
      { param: 'lookback', delta_pct: 10, perturbed_value: '22', oos_sharpe: '1.23', oos_return: '0.1164', sharpe_drop_pct: '2.38' },
    ],
  },
  gate: { passed: true, reasons: [] },
};

function demoStream(runId: string, iterations: number, requestId: string, signal?: AbortSignal | null) {
  const steps: Array<{ event: ResearchEvent['event']; node: string; summary: string; iteration: number }> = [];
  for (let iteration = 1; iteration <= iterations; iteration++) {
    steps.push(
      { event: 'node_started', node: 'Strategist', summary: '生成 ETF 动量轮动方案。', iteration },
      { event: 'tool_called', node: 'SandboxValidator', summary: '调用策略沙箱验证信号。', iteration },
      { event: 'sandbox_result', node: 'SandboxValidator', summary: '策略通过沙箱验证。', iteration },
      { event: 'backtest_completed', node: 'BacktestEvaluator', summary: '回测及样本外评估已完成。', iteration },
    );
    if (iteration < iterations) steps.push({ event: 'reflection_triggered', node: 'Reflector', summary: '调整参数并进入下一轮验证。', iteration });
  }
  steps.push({ event: 'run_completed', node: 'BacktestEvaluator', summary: '策略已通过晋升门禁，可以查看诊断。', iteration: iterations });
  const events = steps.map((step, index) => (): ResearchEvent => {
    const terminal = step.event === 'run_completed';
    return { event: step.event, data: {
      event_id: runId + '-' + (index + 1), run_id: runId, node: step.node, iteration: step.iteration,
      timestamp: new Date().toISOString(), summary: step.summary,
      payload: terminal ? { strategy_id: report.strategy_id, report_id: report.report_id } : {},
      token_usage: terminal ? { prompt_tokens: 1850, completion_tokens: 713, total_tokens: 2563 }
        : { prompt_tokens: 640, completion_tokens: 221, total_tokens: 861 },
      estimated_cost_usd: terminal ? '0.003180' : '0.001120',
    } };
  });
  return streamEvents(events, requestId, signal);
}

function streamEvents(events: Array<() => ResearchEvent | RiskDebateEvent>, requestId: string, signal?: AbortSignal | null,
  onEnd?: () => void) {
  const encoder = new TextEncoder();
  let index = 0;
  let timer: ReturnType<typeof setTimeout>;
  let abort: () => void;
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      abort = () => {
        clearTimeout(timer);
        controller.error(new DOMException('Aborted', 'AbortError'));
      };
      if (signal?.aborted) return abort();
      signal?.addEventListener('abort', abort, { once: true });
      function tick() {
        const { event, data } = events[index++]();
        if (index === events.length) onEnd?.();
        controller.enqueue(encoder.encode('id: ' + data.event_id + '\nevent: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'));
        if (index === events.length) {
          signal?.removeEventListener('abort', abort);
          controller.close();
        } else timer = setTimeout(tick, 340);
      }
      timer = setTimeout(tick, 220);
    },
    cancel() {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
    },
  });
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream', 'X-Request-Id': requestId } });
}

function demoDebate(debate_id: string, { symbols, as_of_date }: RiskDebateRequest) {
  const created_at = new Date().toISOString();
  const expires_at = new Date(Date.now() + 86400000).toISOString();
  const evidence: EvidenceRecord[] = [
    { evidence_id: debate_id + '-bars', source: 'market_bars', title: 'ETF 日线量价摘要',
      summary: '演示日线显示近期成交量放大，部分标的波动高于前一观察窗口。',
      published_at: as_of_date + 'T07:00:00Z', symbols, content_hash: 'demo-bars' },
    { evidence_id: debate_id + '-notice', source: 'exchange_notice', title: 'ETF 交易风险提示样本',
      summary: '演示公告提示关注份额净值与二级市场价格的偏离。',
      published_at: as_of_date + 'T07:30:00Z', symbols, url: 'https://example.invalid/notices/etf', content_hash: 'demo-notice' },
  ];
  const overlay: RiskOverlay = {
    overlay_id: debate_id + '-overlay', debate_id, as_of_date, exposure_scale: '0.600000',
    symbol_caps: Object.fromEntries(symbols.map((symbol) => [symbol, '0.2500'])),
    rationale: '近期波动与量价分化扩大，建议收敛整体敞口和单标的权重。',
    evidence_ids: evidence.map(({ evidence_id }) => evidence_id), created_at, expires_at,
  };
  const events: RiskDebateEvent[] = [];
  function emit(event: RiskDebateEvent['event'], role: RiskDebateEvent['data']['role'], summary: string, records: EvidenceRecord[] = [],
    payload: Record<string, unknown> = {}) {
    const opinion = event === 'expert_opinion' || event === 'overlay_decided';
    events.push({ event, data: {
      event_id: debate_id + '-' + (events.length + 1), debate_id, role, timestamp: created_at, summary,
      evidence_ids: records.map(({ evidence_id }) => evidence_id), payload,
      token_usage: opinion ? { prompt_tokens: 320, completion_tokens: 110, total_tokens: 430 }
        : { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
      estimated_cost_usd: opinion ? '0.000800' : '0.000000',
    } });
  }
  const experts = [
    ['QuantFactorAnalyst', '波动升高，短期趋势信号的稳定性下降。', evidence[0]],
    ['MacroSentimentAnalyst', '量价分化明显，建议降低整体风险暴露。', evidence[0]],
    ['AnnouncementRiskAnalyst', '应跟踪偏离净值的标的和相关公告。', evidence[1]],
    ['ChiefRiskOfficer', overlay.rationale, evidence[1]],
  ] as const;
  for (const [role, summary, record] of experts) {
    emit('expert_started', role, '开始核对证据。');
    emit('evidence_fetched', null, record.title, [record]);
    emit('expert_opinion', role, summary, [record]);
  }
  emit('overlay_decided', 'ChiefRiskOfficer', overlay.rationale, evidence, { overlay });
  emit('debate_completed', 'ChiefRiskOfficer', '风控建议已保存。', evidence);
  return { overlay, evidence, events, completed: false };
}

const demoMlRequest: CreateMLModelRequest = {
  name: '宽基 ETF 岭回归', model_type: 'ridge', universe: etfs.map(([symbol]) => symbol),
  start_date: '2024-01-02', end_date: dates[17],
};

function demoMlModel(model_id: string, request: CreateMLModelRequest): MLModelDetail {
  const { name, model_type, universe, start_date, end_date, benchmark_symbol = benchmark, ...options } = request;
  const ridge = model_type === 'ridge';
  return {
    model_id, name, model_type, universe, start_date, end_date, benchmark_symbol,
    status: 'TRAINED', strategy_id: null, version_id: null, created_at: createdAt,
    config: {
      horizon_days: 5, retrain_every_days: 20, window_mode: 'expanding', train_window_days: 120,
      top_k: 2, max_weight: '0.40', initial_cash: '100000.00',
      commission_rate: '0.0003', min_commission: '5.00', slippage_bps: 5, ...options,
      min_score: String(options.min_score ?? '0.0'),
      hyperparams: {
        ...(ridge ? { alpha: 1 } : { n_estimators: 60, learning_rate: 0.05, max_depth: 3, num_leaves: 7, min_child_samples: 10 }),
        ...options.hyperparams,
      },
    },
    oos_summary: { total_return: '0.10846', annualized_return: '0.1290', sharpe_ratio: '1.18', max_drawdown: '0.0115' },
    diagnostics: {
      oos_ic_mean: ridge ? '0.0842' : null, oos_rank_ic_mean: ridge ? '0.1050' : null,
      oos_icir: ridge ? '0.42' : null, oos_rank_icir: ridge ? '0.51' : null,
      is_ic_mean: '0.1820', ic_decay: ridge ? '0.0978' : null, valid_ic_days: ridge ? dates.length : 0, refit_count: 1,
      top_features: [
        { feature_name: 'ROC_20', label: '20 日区间动量收益率', importance: '0.1850' },
        { feature_name: 'STD_20', label: '20 日收益波动率', importance: '0.1470' },
      ],
    },
    equity_curve: report.equity_curve.map((point, index) => ({ ...point, cash: index === 0 ? '100000.00' : '60000.00' })),
    refit_audit: [{ signal_date: '2026-08-31', train_start_date: '2024-01-02', train_end_date: '2026-08-24',
      max_label_date: '2026-08-31', train_samples: 575 }],
    gate: null,
  };
}

function mlSummary(model: MLModelDetail): MLModelSummary {
  const { model_id, name, model_type, status, universe, start_date, end_date, oos_summary, strategy_id, version_id, created_at } = model;
  const { oos_rank_ic_mean, oos_rank_icir } = model.diagnostics;
  return { model_id, name, model_type, status, universe, start_date, end_date, oos_summary, oos_rank_ic_mean,
    oos_rank_icir, strategy_id, version_id, created_at };
}

export function createDemoTransport(): Transport {
  const rejected: BacktestReport = {
    ...report, report_id: 'demo-gate-failed', strategy_id: 'demo-reversal', version_id: 'demo-reversal-v1',
    status: 'GATE_FAILED', trials_count: 13,
    robustness: report.robustness && { ...report.robustness, passed: false },
    gate: { passed: false, reasons: ['参数扰动后的 OOS 夏普降幅超过门槛。'] },
  };
  const strategies: StrategyDetail[] = [report, rejected].map((item) => ({
    strategy_id: item.strategy_id, name: item === report ? '多窗口 ETF 动量轮动' : '低波动均值回归',
    description: '契约演示策略', status: item.status === 'VERIFIED' ? 'VERIFIED' : 'GATE_FAILED',
    universe: [benchmark], benchmark_symbol: benchmark, trials_count: item.trials_count,
    versions: [{ version_id: item.version_id, version_no: 1, code: '', params: { lookback: 20 }, created_at: createdAt }],
    latest_report: item,
  }));
  const models = new Map([
    ['demo-ml-ridge', demoMlModel('demo-ml-ridge', demoMlRequest)],
    ['demo-ml-lightgbm', demoMlModel('demo-ml-lightgbm', {
      ...demoMlRequest, name: '行业轮动 LightGBM', model_type: 'lightgbm', window_mode: 'rolling',
    })],
  ]);
  const accounts = new Map<string, {
    dashboard: Dashboard; name: string; lastTradeDate: string | null; settlements: Map<string, EodResponse>;
  }>();

  function openAccount(portfolio_id: string, strategy_id: string, version_id: string, cash: string, name: string) {
    accounts.set(portfolio_id, {
      name, lastTradeDate: null, settlements: new Map(),
      dashboard: { portfolio_id, strategy_id, version_id, status: 'PAPER_ACTIVE', cash, total_equity: cash,
        total_return: '0.0000', max_drawdown: '0.0000', positions: [], nav_curve: [], monthly_returns: [], orders: [] },
    });
  }
  let nextId = 0;
  const runs = new Map<string, number>();
  const debates = new Map<string, ReturnType<typeof demoDebate>>();
  const receipts = new Map<string, { signature: string; data: unknown }>();

  return async (input, init) => {
    const url = new URL(input, 'http://demo.local');
    const path = url.pathname.slice('/api/v1'.length);
    const method = init?.method ?? 'GET';
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : {};
    const requestId = 'demo-request-' + ++nextId;
    const respond = (data: unknown, status = 200) => Response.json(data, { status, headers: { 'X-Request-Id': requestId } });
    const fail = (status: number, code: string, message: string, details: unknown[] = []) => respond({ code, message, details }, status);

    function write(action: () => unknown | Response, status = 200) {
      const key = new Headers(init?.headers).get('Idempotency-Key');
      if (!key) return fail(400, 'MISSING_IDEMPOTENCY_KEY', '缺少幂等键');
      const signature = JSON.stringify([path, body]);
      const receipt = receipts.get(key);
      if (receipt) return receipt.signature === signature ? respond(receipt.data, status) :
        fail(409, 'IDEMPOTENCY_KEY_CONFLICT', '幂等键已用于不同请求');
      const data = action();
      if (data instanceof Response) return data;
      receipts.set(key, { signature, data });
      return respond(data, status);
    }

    if (path === '/ml/models') {
      if (method === 'GET') return respond({ items: [...models.values()].map(mlSummary).reverse() });
      if (method === 'POST') return write(() => {
        const request: CreateMLModelRequest = body;
        if (!request.name?.trim() || !['ridge', 'lightgbm'].includes(request.model_type)
          || !Array.isArray(request.universe) || new Set(request.universe).size < 3
          || new Set(request.universe).size !== request.universe.length
          || !request.start_date || !request.end_date || request.start_date >= request.end_date) {
          return fail(422, 'VALIDATION_ERROR', '请填写有效的模型名称、类型、日期范围和至少 3 只不同的 ETF');
        }
        if (request.start_date > demoMlRequest.start_date || request.end_date < demoMlRequest.end_date) {
          return fail(422, 'INSUFFICIENT_MARKET_DATA',
            '演示训练需要覆盖 2024-01-02 至 2026-09-24 的固定样本区间。');
        }
        const modelId = 'demo-ml-' + requestId;
        const model = demoMlModel(modelId, { ...request, name: request.name.trim() });
        models.set(modelId, model);
        return model;
      }, 201);
    }
    const mlRoute = /^\/ml\/models\/([^/]+)(?:\/(evaluate|promote))?$/.exec(path);
    if (mlRoute) {
      const id = decodeURIComponent(mlRoute[1]);
      const model = models.get(id);
      if (!model) return fail(404, 'ML_MODEL_NOT_FOUND', '模型不存在');
      if (!mlRoute[2] && method === 'GET') return respond(model);
      if (mlRoute[2] === 'evaluate' && method === 'POST') {
        if (model.status === 'PAPER_ACTIVE') return fail(409, 'ALREADY_ACTIVE', '模型已晋升模拟盘');
        const passed = model.diagnostics.oos_rank_ic_mean !== null;
        const result: MLModelDetail = { ...model, status: passed ? 'VERIFIED' : 'GATE_FAILED', gate: {
          passed, reasons: passed ? [] : ['有效截面不足，无法验证样本外预测质量。'],
          robustness: { variants: [{ param: 'retrain_every_days', factor: '0.9', value: '18',
            sharpe_ratio: '1.12', total_return: '0.0960', passed }] },
        } };
        models.set(id, result);
        return respond(result);
      }
      if (mlRoute[2] === 'promote' && method === 'POST') return write(() => {
        if (model.status === 'PAPER_ACTIVE') return fail(409, 'ALREADY_ACTIVE', '模型已晋升模拟盘');
        if (model.status !== 'VERIFIED') return fail(422, 'GATE_NOT_PASSED', '模型未通过稳健性门禁', model.gate?.reasons);
        if (typeof body.initial_cash !== 'string' || !Number.isFinite(Number(body.initial_cash)) || Number(body.initial_cash) <= 0) {
          return fail(422, 'VALIDATION_ERROR', '初始资金必须大于 0');
        }
        const result: MLPromoteResponse = {
          portfolio_id: id + '-paper', strategy_id: id + '-strategy', version_id: id + '-v1', model_id: id, status: 'PAPER_ACTIVE',
        };
        const { strategy_id, version_id, status, portfolio_id } = result;
        openAccount(portfolio_id, strategy_id, version_id, body.initial_cash, model.name);
        models.set(id, { ...model, strategy_id, version_id, status });
        return result;
      });
    }

    const query = url.searchParams;
    const latestDebate = (day: string | null, symbol?: string | null) => [...debates.values()]
      .filter(({ completed, overlay }) => completed && overlay.expires_at > new Date().toISOString()
        && (!day || overlay.as_of_date <= day) && (!symbol || symbol in overlay.symbol_caps))
      .reverse().sort((a, b) => b.overlay.as_of_date.localeCompare(a.overlay.as_of_date))[0];

    if (path === '/factors/catalog' && method === 'GET') {
      const family = query.get('family');
      return respond({ items: factors.filter((factor) => !family || factor.family === family) });
    }
    if (path === '/market/anomalies' && method === 'GET') {
      const symbols = query.get('symbols')?.split(',');
      const portfolio = query.get('portfolio_id');
      const day = query.get('as_of_date') ?? anomalies.as_of_date;
      const items = anomalies.items.filter((item) => day === item.trade_date &&
        (!symbols || (item.symbol !== null && symbols.includes(item.symbol))) &&
        (!portfolio || !item.portfolio_id || item.portfolio_id === portfolio));
      return respond({ ...anomalies, as_of_date: day, items });
    }
    if (path === '/research/memory' && method === 'GET') {
      const items = [memory, { ...memory, memory_id: 'demo-memory-previous', is_sota: false,
        concise_knowledge: '缩短换仓间隔会增加震荡市换手，比较周频和月频策略的样本外表现。',
        created_at: '2026-12-07T07:00:00Z' }];
      return respond({ items: items.filter((item) => query.get('sota_only') !== 'true' || item.is_sota)
        .slice(0, Number(query.get('limit') ?? 20)) });
    }
    if (path === '/risk/debates' && method === 'POST') return write(() => {
      const input: RiskDebateRequest = body;
      if (!/^\d{4}-\d{2}-\d{2}$/.test(input.as_of_date) || !Array.isArray(input.symbols) || !input.symbols.length
        || input.symbols.some((symbol) => !etfs.some(([known]) => known === symbol))) {
        return fail(422, 'VALIDATION_ERROR', '请选择交易日和已支持的 ETF');
      }
      const debate_id = 'demo-debate-' + nextId;
      debates.set(debate_id, demoDebate(debate_id, input));
      return { debate_id, status: 'PENDING', overlay: null } satisfies RiskDebateRun;
    }, 202);
    const debateStream = /^\/risk\/debates\/([^/]+)\/stream$/.exec(path);
    if (debateStream && method === 'GET') {
      const debate = debates.get(decodeURIComponent(debateStream[1]));
      return debate ? streamEvents(debate.events.map((event) => () => event), requestId, init?.signal, () => { debate.completed = true; })
        : fail(404, 'DEBATE_NOT_FOUND', '风控辩论不存在');
    }
    if (path === '/risk/overlays/latest' && method === 'GET') {
      const debate = latestDebate(query.get('as_of_date'), query.get('symbol'));
      return respond({ overlay: debate?.overlay ?? null, evidence: debate?.evidence ?? [] } satisfies LatestOverlayResponse);
    }

    if (path === '/market/sync') return write(() => body.start_date > body.end_date
      ? fail(400, 'INVALID_DATE_RANGE', '开始日期晚于结束日期')
      : { market: 'CN_ETF', synced_symbols: body.symbols ?? etfs.map(([symbol]) => symbol), inserted_rows: 18,
          updated_rows: 0, latest_trade_date: dates.at(-1), source_used: 'contract-demo' });
    if (path === '/market/bars') {
      const symbol = query.get('symbol');
      const start = query.get('start_date') ?? '';
      const end = query.get('end_date') ?? '';
      if (start > end) return fail(400, 'INVALID_DATE_RANGE', '开始日期晚于结束日期');
      if (!etfs.some(([value]) => value === symbol)) return fail(404, 'SYMBOL_NOT_FOUND', '标的不存在');
      return respond({ symbol, market: 'CN_ETF', adjust: query.get('adjust') ?? 'qfq',
        bars: bars.filter((bar) => bar.trade_date >= start && bar.trade_date <= end) });
    }
    if (path === '/research/runs') {
      const { prompt, universe, max_iterations = 3 }: ResearchRequest = body;
      if (!prompt?.trim() || !universe?.length || ![1, 2, 3].includes(max_iterations)) {
        return fail(422, 'VALIDATION_ERROR', '请填写研究想法并选择标的');
      }
      const runId = 'demo-run-' + nextId;
      runs.set(runId, max_iterations);
      return respond({ run_id: runId, status: 'PENDING' }, 202);
    }
    const stream = /^\/research\/runs\/([^/]+)\/stream$/.exec(path);
    if (stream) {
      const runId = decodeURIComponent(stream[1]);
      const iterations = runs.get(runId);
      return iterations ? demoStream(runId, iterations, requestId, init?.signal)
        : fail(404, 'HTTP_ERROR', '运行不存在');
    }

    if (path === '/strategies' && method === 'GET') return respond({
      items: strategies.map(({ strategy_id, name, status, universe, benchmark_symbol, trials_count, versions }) => ({
        strategy_id, name, status, universe, benchmark_symbol, trials_count,
        latest_version_id: versions.at(-1)?.version_id, latest_version_no: versions.at(-1)?.version_no, updated_at: createdAt,
      })),
    });
    if (path === '/strategies' && method === 'POST') {
      const strategy_id = 'demo-strategy-' + nextId;
      const version = { version_id: strategy_id + '-v1', version_no: 1, code: body.code, params: body.params ?? {}, created_at: createdAt };
      const strategy: StrategyDetail = {
        strategy_id, name: body.name, description: body.description ?? '', universe: body.universe,
        benchmark_symbol: body.benchmark_symbol ?? benchmark, status: 'DRAFT', trials_count: 0,
        versions: [version], latest_report: null,
      };
      strategies.push(strategy);
      return respond({ strategy_id, version_id: version.version_id, version_no: 1, name: strategy.name,
        universe: strategy.universe, benchmark_symbol: strategy.benchmark_symbol, status: 'DRAFT', created_at: createdAt }, 201);
    }
    const strategyRoute = /^\/strategies\/([^/]+)(?:\/(versions|backtest|promote))?$/.exec(path);
    if (strategyRoute) {
      const strategy = strategies.find(({ strategy_id }) => strategy_id === decodeURIComponent(strategyRoute[1]));
      if (!strategy) return fail(404, 'STRATEGY_NOT_FOUND', '策略不存在');
      if (!strategyRoute[2]) return respond(strategy);
      if (strategyRoute[2] === 'versions') {
        const version_no = (strategy.versions.at(-1)?.version_no ?? 0) + 1;
        const version_id = strategy.strategy_id + '-v' + version_no;
        strategy.versions.push({ version_id, version_no, code: body.code, params: body.params ?? {}, created_at: createdAt });
        strategy.status = 'DRAFT';
        return respond({ strategy_id: strategy.strategy_id, version_id, version_no, status: 'DRAFT', created_at: createdAt }, 201);
      }
      if (strategyRoute[2] === 'backtest') {
        if (body.start_date > body.end_date) return fail(400, 'INVALID_DATE_RANGE', '开始日期晚于结束日期');
        if (!strategy.versions.some(({ version_id }) => version_id === body.version_id)) return fail(404, 'VERSION_NOT_FOUND', '版本不存在');
        const sample = strategy.strategy_id === rejected.strategy_id ? rejected : report;
        strategy.trials_count++;
        const result: BacktestReport = { ...sample, report_id: 'demo-report-' + nextId, strategy_id: strategy.strategy_id,
          version_id: body.version_id, trials_count: strategy.trials_count };
        if (!body.walk_forward) Object.assign(result, { status: 'BACKTEST_ONLY', walk_forward: null, robustness: null, gate: null });
        strategy.latest_report = result;
        strategy.status = result.status === 'BACKTEST_ONLY' ? 'DRAFT' : result.status;
        return respond(result);
      }
      return write(() => {
        if (accounts.get('demo-paper')?.dashboard.strategy_id === strategy.strategy_id) return fail(409, 'ALREADY_ACTIVE', '策略已上架');
        const candidate = strategy.latest_report;
        if (strategy.status !== 'VERIFIED' || candidate?.version_id !== body.version_id || !candidate?.gate?.passed) {
          return fail(409, 'GATE_NOT_PASSED', '策略未通过晋升门禁', candidate?.gate?.reasons ?? []);
        }
        strategy.status = 'PAPER_ACTIVE';
        openAccount('demo-paper', strategy.strategy_id, body.version_id, body.initial_cash, strategy.name);
        return { portfolio_id: 'demo-paper', strategy_id: strategy.strategy_id, version_id: body.version_id,
          status: 'PAPER_ACTIVE', initial_cash: body.initial_cash, created_at: createdAt };
      });
    }
    if (path === '/paper/portfolios') return respond({
      items: [...accounts.values()].map(({ dashboard, name, lastTradeDate }) => ({
        portfolio_id: dashboard.portfolio_id, strategy_id: dashboard.strategy_id, version_id: dashboard.version_id,
        status: dashboard.status, cash: dashboard.cash, total_equity: dashboard.total_equity,
        total_return: dashboard.total_return, max_drawdown: dashboard.max_drawdown, last_trade_date: lastTradeDate,
        strategy_name: name,
      })),
    });
    const paperRoute = /^\/paper\/portfolios\/([^/]+)\/(dashboard|run-eod|reviews)$/.exec(path);
    if (paperRoute) {
      const paper = accounts.get(decodeURIComponent(paperRoute[1]));
      if (!paper) {
        return fail(404, 'PORTFOLIO_NOT_FOUND', '模拟账户不存在');
      }
      const { dashboard, settlements, lastTradeDate } = paper;
      if (paperRoute[2] === 'dashboard') return respond(dashboard);
      if (paperRoute[2] === 'reviews') return respond({
        items: [...settlements.values()].flatMap(({ attribution_summary }) => attribution_summary ? [attribution_summary] : [])
          .sort((a, b) => b.trade_date.localeCompare(a.trade_date)).slice(0, Number(query.get('limit') ?? 20)),
      });
      const account = dashboard;
      return write(() => {
        const day = body.as_of_date;
        const existing = settlements.get(day);
        if (existing) return existing;
        if (!dates.some((date) => date === day)) return fail(409, 'NOT_TRADING_DAY', '演示交易日限于行情样本中的日期');
        const orders = trades.slice(0, 2).map((trade) => ({ ...trade, order_id: trade.order_id + '-' + day, trade_date: day }));
        paper.lastTradeDate = !lastTradeDate || day > lastTradeDate ? day : lastTradeDate;
        const snapshot = { trade_date: day, cash: '95689.81', market_value: '4285.00',
          total_equity: '99974.81', drawdown: '-0.0003', benchmark_equity: '100120.00' };
        paper.dashboard = { ...account, cash: snapshot.cash, total_equity: snapshot.total_equity, total_return: '-0.0003',
          max_drawdown: snapshot.drawdown, orders: [...account.orders, ...orders], monthly_returns: [{ year: 2026, month: 9, return_pct: '-0.0003' }],
          positions: [{ symbol: benchmark, total_qty: 1000, available_qty: 0, frozen_qty: 1000, avg_cost: '4.285',
            last_price: '4.285', market_value: snapshot.market_value, unrealized_pnl: '0.00' }],
          nav_curve: [...account.nav_curve, { trade_date: day, equity: snapshot.total_equity,
            drawdown: snapshot.drawdown, benchmark_equity: snapshot.benchmark_equity }].sort((a, b) => a.trade_date.localeCompare(b.trade_date)),
        };
        const applied_overlay = body.apply_risk_overlay ? latestDebate(day, benchmark)?.overlay ?? null : null;
        const attribution_summary: AttributionReview = {
          review_id: 'demo-review-' + day, portfolio_id: account.portfolio_id, trade_date: day,
          headline: '模拟账户权益 ¥99,974.81，沪深 300 ETF 是当日主要持仓。',
          summary: applied_overlay ? '本次结算使用风控叠加层。成交仍受模拟盘撮合规则约束。'
            : '本次结算未应用风控叠加层。账户变动主要来自手续费和撮合滑点。',
          top_contributors: [], top_detractors: [{ symbol: benchmark, pnl: '-7.140000' }],
          commission_total: '5.000000', slippage_total: '2.140000', overlay_applied: Boolean(applied_overlay),
          suggested_prompts: ['比较沪深 300 ETF 的换仓频率对费用和回撤的影响。'],
          created_at: day + 'T08:05:00Z',
        };
        const result = { portfolio_id: account.portfolio_id, as_of_date: day, settled: true, orders, snapshot,
          applied_overlay, attribution_summary };
        settlements.set(day, result);
        return result;
      });
    }
    return fail(404, 'HTTP_ERROR', '演示路径不存在');
  };
}
