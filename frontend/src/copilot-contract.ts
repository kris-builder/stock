export type AssetType = 'stock' | 'etf';
export type Exchange = 'SH' | 'SZ' | 'BJ';
export type CacheStatus = 'fresh' | 'stale' | 'syncing' | 'empty';

type Decimal = string | null;

export interface SymbolListing {
  symbol: string;
  code: string;
  name: string;
  asset_type: AssetType;
  exchange: Exchange;
  industry: string | null;
}

export interface SymbolSearch {
  items: SymbolListing[];
  source: string;
  as_of: string | null;
}

export interface WatchlistItem {
  id: string;
  symbol: string;
  name: string;
  asset_type: AssetType;
  group_name: string;
  latest_close: Decimal;
  pct_chg: Decimal;
  volume: number | null;
  amount: Decimal;
  trade_date: string | null;
  is_anomaly: boolean;
  cache_status: CacheStatus;
  watch_focus?: string;
  alert_enabled?: boolean;
  quiet_start?: string;
  quiet_end?: string;
  daily_limit?: number;
  anomaly_pct_threshold?: number;
  volume_ratio_threshold?: number;
  last_checked_at?: string | null;
  created_at: string;
}

export interface WatchlistPatch {
  watch_focus?: string;
  alert_enabled?: boolean;
  quiet_start?: string;
  quiet_end?: string;
  daily_limit?: number;
  anomaly_pct_threshold?: number;
  volume_ratio_threshold?: number;
  group_name?: string;
}

export interface WatchlistResponse {
  items: WatchlistItem[];
  as_of: string;
}

export interface AddWatchlistItem {
  symbol: string;
  name?: string;
  asset_type: AssetType | 'auto';
  group_name: string;
}

export interface DeleteWatchlistItem {
  deleted: boolean;
  symbol: string;
}

export interface DailyBar {
  trade_date: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: number | null;
  amount: Decimal;
  pct_chg: Decimal;
}

export interface DailyBars {
  symbol: string;
  name: string;
  asset_type: AssetType;
  adjust: 'qfq';
  source: string;
  as_of: string | null;
  bars: DailyBar[];
}

export interface Citation {
  title: string;
  published_at: string;
  source_name: string;
  source_url: string;
}

export interface FinancialMetric {
  report_period: string;
  report_type: string;
  revenue: Decimal;
  revenue_yoy_pct: Decimal;
  net_profit: Decimal;
  net_profit_yoy_pct: Decimal;
  roe_pct: Decimal;
  gross_margin_pct: Decimal;
  operating_cashflow: Decimal;
  pe_ttm: Decimal;
  pb: Decimal;
}

export interface Breakdown {
  status: 'OK' | 'NO_EVIDENCE';
  symbol: string;
  name: string;
  summary: string;
  beats: string[];
  risks: string[];
  metrics: FinancialMetric[];
  citations: Citation[];
  disclaimer: string;
}

export interface BriefItem {
  symbol: string;
  name: string;
  close: Decimal;
  pct_chg: Decimal;
  volume_ratio: Decimal;
  anomaly_tags: string[];
  attribution: string;
  citations: Citation[];
}

export interface EodBrief {
  trade_date: string | null;
  generated_at: string;
  watchlist_count: number;
  anomaly_count: number;
  prompt_chips: string[];
  items: BriefItem[];
  disclaimer: string;
}

export interface ChatRequest {
  message: string;
  symbol: string | null;
  session_id?: string;
}

export interface ResearchCard {
  source_count?: number;
  task_id?: string; plan_id?: string; report_id?: string; symbol?: string; depth?: string; status?: string;
  stage?: string; section?: string; summary?: string; stop_reason?: string;
  cancel_requested_at?: string; version?: number; questions?: string[]; scope?: string[];
  as_of?: string; effective_budget?: Record<string,number>; items?: ResearchCard[];
}
export interface HistoryMessage {
  seq: number; turn_id: string; entry_type: string; content: string; card?: ChatCard;
}
export interface ChatCard {
  research?: ResearchCard;
  headline: string;
  facts: unknown[]; // The contract specifies an array without an element schema.
  citations: Citation[];
  follow_ups: string[];
  disclaimer: string;
}

interface ChatEventData {
  agent_start: { run_id: string; session_id: string };
  tool_start: { tool_call_id: string; tool_name: string; label: string; args: Record<string, unknown> };
  tool_end: {
    tool_call_id: string;
    tool_name: string;
    status: 'ok' | 'error' | 'blocked';
    duration_ms: number;
    source: string | null;
    as_of: string | null;
  };
  token: { delta: string };
  replace: { reason: 'compliance_guardrail'; content: string };
  card: ChatCard;
  done: { run_id: string; evidence_count: number; compliance_triggered: boolean; duration_ms: number };
}

export type ChatEvent = {
  [Name in keyof ChatEventData]: { event: Name; data: ChatEventData[Name] }
}[keyof ChatEventData];

const fields = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const strings = (data: Record<string, unknown>, ...keys: string[]) =>
  keys.every((key) => typeof data[key] === 'string');
const nullableString = (value: unknown) => value === null || typeof value === 'string';

const chatValidators: Record<keyof ChatEventData, (data: Record<string, unknown>) => boolean> = {
  agent_start: (data) => strings(data, 'run_id', 'session_id'),
  tool_start: (data) => strings(data, 'tool_call_id', 'tool_name', 'label') && fields(data.args),
  tool_end: (data) => strings(data, 'tool_call_id', 'tool_name')
    && (data.status === 'ok' || data.status === 'error' || data.status === 'blocked')
    && Number.isFinite(data.duration_ms) && nullableString(data.source) && nullableString(data.as_of),
  token: (data) => strings(data, 'delta'),
  replace: (data) => data.reason === 'compliance_guardrail' && strings(data, 'content'),
  card: (data) => strings(data, 'headline', 'disclaimer') && Array.isArray(data.facts)
    && Array.isArray(data.follow_ups) && data.follow_ups.every((value) => typeof value === 'string')
    && Array.isArray(data.citations) && data.citations.every((value) =>
      fields(value) && strings(value, 'title', 'published_at', 'source_name', 'source_url')),
  done: (data) => strings(data, 'run_id') && typeof data.compliance_triggered === 'boolean'
    && Number.isFinite(data.evidence_count) && Number.isFinite(data.duration_ms),
};

export function parseChatEvent(name: string, payload: string): ChatEvent | null {
  if (!Object.hasOwn(chatValidators, name)) return null;
  const event = name as keyof ChatEventData;
  const data: unknown = JSON.parse(payload);
  if (!fields(data) || !chatValidators[event](data)) throw new Error('对话事件格式有误，请重试。');
  return { event, data } as ChatEvent;
}
