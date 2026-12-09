export type Decimal = string;
export type StrategyStatus = 'DRAFT' | 'BACKTESTING' | 'GATE_FAILED' | 'VERIFIED' | 'PAPER_ACTIVE' | 'PAUSED' | 'ARCHIVED';
export type ReportStatus = 'BACKTEST_ONLY' | 'GATE_FAILED' | 'VERIFIED';
export type Side = 'BUY' | 'SELL';
export type OrderStatus = 'FILLED' | 'REJECTED';
export type RejectReason =
  | 'LIMIT_UP_BUY_REJECTED' | 'LIMIT_DOWN_SELL_REJECTED' | 'SUSPENDED' | 'T_PLUS_1_FROZEN'
  | 'INSUFFICIENT_CASH' | 'INSUFFICIENT_AVAILABLE_QTY' | 'LOT_SIZE_BELOW_100';

export type ErrorCode =
  | 'MISSING_IDEMPOTENCY_KEY' | 'INVALID_DATE_RANGE' | 'IDEMPOTENCY_KEY_CONFLICT'
  | 'DATA_QUALITY_VIOLATION' | 'MARKET_NOT_IMPLEMENTED' | 'UPSTREAM_DATA_ERROR'
  | 'SYMBOL_NOT_FOUND' | 'STRATEGY_NOT_FOUND' | 'VERSION_NOT_FOUND'
  | 'SANDBOX_VIOLATION' | 'SANDBOX_TIMEOUT' | 'INSUFFICIENT_MARKET_DATA'
  | 'GATE_NOT_PASSED' | 'ALREADY_ACTIVE' | 'VALIDATION_ERROR'
  | 'PORTFOLIO_NOT_FOUND' | 'NOT_TRADING_DAY'
  | 'EVIDENCE_REQUIRED' | 'INVALID_RISK_OVERLAY' | 'EVIDENCE_SOURCE_ERROR' | 'DEBATE_NOT_FOUND' | 'ML_MODEL_NOT_FOUND';

export interface ErrorBody {
  code: string;
  message: string;
  details: unknown[];
}

export interface DateRange { start_date: string; end_date: string }
export interface MarketSyncRequest extends DateRange { market?: 'CN_ETF'; symbols?: string[] }
export interface MarketSyncResponse {
  market: string;
  synced_symbols: string[];
  inserted_rows: number;
  updated_rows: number;
  latest_trade_date: string | null;
  source_used: string;
}

export type Adjust = 'qfq' | 'raw';
export interface BarsQuery extends DateRange { symbol: string; adjust: Adjust }
export interface Bar {
  trade_date: string;
  open: Decimal;
  high: Decimal;
  low: Decimal;
  close: Decimal;
  volume: number | null;
  amount: Decimal | null;
  pct_chg: Decimal | null; // Percentage points from the market feed (1.25 displays as 1.25%).
  upper_limit: Decimal | null;
  lower_limit: Decimal | null;
  is_suspended: boolean | null;
}

export interface BarsResponse {
  symbol: string;
  market: 'CN_ETF';
  adjust: Adjust;
  bars: Bar[];
}

type Params = Record<string, number | string | boolean>;

export interface CreateVersionRequest { code: string; params?: Params }
export interface CreateStrategyRequest extends CreateVersionRequest {
  name: string;
  description?: string;
  universe: string[];
  benchmark_symbol?: string;
}

export interface CreatedVersion {
  strategy_id: string;
  version_id: string;
  version_no: number;
  status: 'DRAFT';
  created_at: string;
}

export interface CreatedStrategy extends CreatedVersion {
  name: string;
  universe: string[];
  benchmark_symbol: string;
}

interface StrategyIdentity {
  strategy_id: string;
  name: string;
  status: StrategyStatus;
  universe: string[];
  benchmark_symbol: string;
  trials_count: number;
}

export interface StrategyItem extends StrategyIdentity {
  latest_version_id: string;
  latest_version_no: number;
  updated_at: string;
}

export interface StrategyDetail extends StrategyIdentity {
  description: string;
  versions: Array<Omit<CreatedVersion, 'strategy_id' | 'status'> & {
    code: string;
    params: Record<string, unknown>;
  }>;
  latest_report: BacktestReport | null;
}

export interface BacktestRequest extends DateRange {
  version_id: string;
  initial_cash: Decimal;
  commission_rate?: Decimal;
  min_commission?: Decimal;
  slippage_bps?: number;
  walk_forward?: boolean;
}

export interface Metrics {
  total_return: Decimal;
  annualized_return: Decimal;
  benchmark_annualized_return: Decimal;
  excess_annualized_return: Decimal;
  sharpe_ratio: Decimal;
  max_drawdown: Decimal;
  max_underwater_days: number;
  win_rate: Decimal;
  turnover_annualized: Decimal;
  total_trades: number;
  total_commission: Decimal;
  ending_equity: Decimal;
}

export interface NavPoint {
  trade_date: string;
  equity: Decimal;
  benchmark_equity: Decimal;
  drawdown: Decimal;
}

export interface TradeRecord {
  order_id: string;
  trade_date: string;
  symbol: string;
  side: Side;
  requested_qty: number;
  filled_qty: number;
  price: Decimal;
  commission: Decimal;
  slippage: Decimal;
  status: OrderStatus;
  reject_reason: RejectReason | null;
}

export interface MonthlyReturn { year: number; month: number; return_pct: Decimal }

export interface BacktestReport {
  report_id: string;
  strategy_id: string;
  version_id: string;
  status: ReportStatus;
  trials_count: number;
  metrics: Metrics;
  equity_curve: Array<NavPoint & { cash: Decimal }>;
  trades: TradeRecord[];
  monthly_returns: MonthlyReturn[];
  walk_forward: {
    folds: Array<{
      fold_index: number;
      is_start: string;
      is_end: string;
      oos_start: string;
      oos_end: string;
      oos_sharpe: Decimal;
      oos_return: Decimal;
      oos_max_drawdown: Decimal;
    }>;
    oos_metrics: Metrics;
    regime_breakdown: Array<{
      regime: 'BULL' | 'BEAR' | 'SIDEWAYS';
      days: number;
      return_pct: Decimal;
      max_drawdown: Decimal;
    }>;
  } | null;
  robustness: {
    passed: boolean;
    baseline_sharpe: Decimal;
    perturbations: Array<{
      param: string;
      delta_pct: number;
      perturbed_value: Decimal;
      oos_sharpe: Decimal;
      oos_return: Decimal;
      sharpe_drop_pct: Decimal; // Percentage points, like delta_pct.
    }>;
  } | null;
  gate: { passed: boolean; reasons: string[] } | null;
}

export interface PromoteRequest { version_id: string; initial_cash: Decimal }
export interface PromoteResponse extends PromoteRequest {
  portfolio_id: string;
  strategy_id: string;
  status: 'PAPER_ACTIVE';
  created_at: string;
}

export interface ResearchRequest {
  prompt: string;
  universe: string[];
  model_profile?: string;
  max_iterations?: 1 | 2 | 3;
}
export interface ResearchRun { run_id: string; status: 'PENDING' | 'RUNNING' }

export const researchEvents = [
  'node_started', 'tool_called', 'sandbox_result', 'backtest_completed',
  'reflection_triggered', 'run_completed', 'run_failed',
] as const;

export interface ResearchEvent {
  event: typeof researchEvents[number];
  data: {
    event_id: string;
    run_id: string;
    node: string;
    iteration: number;
    timestamp: string;
    summary: string;
    payload: Record<string, unknown>;
    token_usage: { prompt_tokens: number; completion_tokens: number; total_tokens: number };
    estimated_cost_usd: Decimal;
  };
}

interface PortfolioIdentity {
  portfolio_id: string;
  strategy_id: string;
  version_id: string;
  status: string;
  cash: Decimal;
  total_equity: Decimal;
  total_return: Decimal;
  max_drawdown: Decimal;
}

export interface PortfolioItem extends PortfolioIdentity {
  strategy_name: string;
  last_trade_date: string | null;
}

export interface Dashboard extends PortfolioIdentity {
  positions: Array<{
    symbol: string;
    total_qty: number;
    available_qty: number;
    frozen_qty: number;
    avg_cost: Decimal;
    last_price: Decimal;
    market_value: Decimal;
    unrealized_pnl: Decimal;
  }>;
  nav_curve: NavPoint[];
  monthly_returns: MonthlyReturn[];
  orders: TradeRecord[];
}

export interface EodRequest { as_of_date: string; apply_risk_overlay?: boolean }
export interface EodResponse {
  as_of_date: string;
  portfolio_id: string;
  settled: boolean;
  orders: TradeRecord[];
  snapshot: Omit<NavPoint, 'equity'> & {
    cash: Decimal;
    market_value: Decimal;
    total_equity: Decimal;
  };
  applied_overlay?: RiskOverlay | null;
  attribution_summary?: AttributionReview | null;
}

export interface FactorCatalogItem {
  name: string;
  family: 'kbar' | 'rolling';
  default_window: number;
  min_warmup_days: number;
  formula: string;
  description: string;
}

export interface AnomalyItem {
  symbol: string | null;
  portfolio_id: string | null;
  trade_date: string;
  anomaly_type: 'PRICE_SPIKE' | 'PRICE_DROP' | 'VOLUME_SURGE' | 'DRAWDOWN_ALERT';
  severity: 'MEDIUM' | 'HIGH';
  metric_value: Decimal;
  threshold: Decimal;
  summary: string;
  suggested_prompt: string;
}

export interface AnomaliesResponse {
  as_of_date: string;
  thresholds: { pct_chg_abs: Decimal; volume_ratio: Decimal; drawdown_alert: Decimal };
  items: AnomalyItem[];
}

export interface ResearchMemoryItem {
  memory_id: string;
  run_id: string;
  strategy_id: string | null;
  version_id: string | null;
  hypothesis: string;
  reason: string;
  concise_observation: string;
  concise_knowledge: string;
  metrics_vector: {
    oos_sharpe: Decimal | null;
    oos_annualized_return: Decimal | null;
    oos_excess_return: Decimal | null;
    max_drawdown: Decimal | null;
    win_rate: Decimal | null;
    turnover: Decimal | null;
    robustness_passed: boolean | null;
    gate_passed: boolean;
  };
  is_sota: boolean;
  created_at: string;
}

export interface RiskOverlay {
  overlay_id: string;
  debate_id: string;
  as_of_date: string;
  exposure_scale: Decimal;
  symbol_caps: Record<string, Decimal>;
  rationale: string;
  evidence_ids: string[];
  created_at: string;
  expires_at: string;
}

export interface EvidenceRecord {
  evidence_id: string;
  source: string;
  title: string;
  summary: string;
  published_at: string;
  symbols: string[];
  url?: string | null;
  content_hash: string;
}

export interface RiskDebateRequest {
  symbols: string[];
  as_of_date: string;
  portfolio_id?: string;
  horizon_days?: number;
}

export interface RiskDebateRun {
  debate_id: string;
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED';
  overlay: RiskOverlay | null;
}

export const riskDebateEvents = [
  'expert_started', 'evidence_fetched', 'expert_opinion', 'overlay_decided', 'debate_completed', 'debate_failed',
] as const;

export interface RiskDebateEvent {
  event: typeof riskDebateEvents[number];
  data: Omit<ResearchEvent['data'], 'run_id' | 'node' | 'iteration'> & {
    debate_id: string;
    role: string | null;
    evidence_ids: string[];
  };
}

export interface LatestOverlayResponse {
  overlay: RiskOverlay | null;
  evidence: EvidenceRecord[];
}

export interface AttributionReview {
  review_id: string;
  portfolio_id: string;
  trade_date: string;
  headline: string;
  summary: string;
  top_contributors: Array<{ symbol: string; pnl: Decimal }>;
  top_detractors: Array<{ symbol: string; pnl: Decimal }>;
  commission_total: Decimal;
  slippage_total: Decimal;
  overlay_applied: boolean;
  suggested_prompts: string[];
  created_at: string;
}

export type MLModelType = 'ridge' | 'lightgbm';
export type MLWindowMode = 'expanding' | 'rolling';
export type MLModelStatus = 'TRAINED' | 'VERIFIED' | 'GATE_FAILED' | 'PAPER_ACTIVE';

interface MLConfig {
  horizon_days: number;
  retrain_every_days: number;
  window_mode: MLWindowMode;
  train_window_days: number;
  top_k: number;
  max_weight: Decimal;
  min_score: Decimal;
  initial_cash: Decimal;
  commission_rate: Decimal;
  min_commission: Decimal;
  slippage_bps: number;
  hyperparams: Record<string, number>;
}

export interface CreateMLModelRequest extends DateRange, Partial<Omit<MLConfig, 'min_score'>> {
  name: string;
  model_type: MLModelType;
  universe: string[];
  benchmark_symbol?: string;
  min_score?: Decimal | number;
}

export interface MLTopFeature {
  feature_name: string;
  label: string;
  importance: Decimal;
}

export interface MLDiagnostics {
  oos_ic_mean: Decimal | null;
  oos_rank_ic_mean: Decimal | null;
  oos_icir: Decimal | null;
  oos_rank_icir: Decimal | null;
  is_ic_mean: Decimal | null;
  ic_decay: Decimal | null;
  valid_ic_days: number;
  refit_count: number;
  top_features: MLTopFeature[];
}

export interface MLOosSummary {
  total_return: Decimal;
  annualized_return: Decimal;
  sharpe_ratio: Decimal;
  max_drawdown: Decimal;
}

export interface MLRefitAuditItem {
  signal_date: string;
  train_start_date: string;
  train_end_date: string;
  max_label_date: string;
  train_samples: number;
}

export interface MLGateReport {
  passed: boolean;
  reasons: string[];
  robustness: {
    variants: Array<{
      param: string;
      factor: Decimal;
      value: Decimal;
      sharpe_ratio: Decimal;
      total_return: Decimal;
      passed: boolean;
    }>;
  };
}

interface MLModelIdentity extends DateRange {
  model_id: string;
  name: string;
  model_type: MLModelType;
  status: MLModelStatus;
  strategy_id: string | null;
  version_id: string | null;
  universe: string[];
  oos_summary: MLOosSummary;
  created_at: string;
}

export interface MLModelDetail extends MLModelIdentity {
  benchmark_symbol: string;
  config: MLConfig;
  diagnostics: MLDiagnostics;
  equity_curve: Array<NavPoint & { cash: Decimal }>;
  refit_audit: MLRefitAuditItem[];
  gate: MLGateReport | null;
}

export interface MLModelSummary extends MLModelIdentity {
  oos_rank_ic_mean: Decimal | null;
  oos_rank_icir: Decimal | null;
}

export interface MLPromoteResponse {
  portfolio_id: string;
  strategy_id: string;
  version_id: string;
  model_id: string;
  status: 'PAPER_ACTIVE';
}
