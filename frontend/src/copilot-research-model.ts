export const sources: Record<string, string> = {
  get_market_snapshot: '行情',
  get_financial_metrics: '财务指标',
  search_announcements: '公告',
  get_market_news: '新闻快讯',
  public_web_search: '公开网页搜索',
};
export const defaultScope = [
  'get_market_snapshot',
  'get_financial_metrics',
  'search_announcements',
  'get_market_news',
];
export const limits: Record<string, string> = {
  max_steps: '步数',
  max_duration_seconds: '时长（秒）',
};
export const presets: Record<string, string[]> = {
  全面研究: ['近期行情与估值如何？', '营收、利润与现金流有哪些变化？', '近期有哪些重大公告与风险？'],
  财务质量: ['营收、毛利与净利润如何变化？', '经营现金流与利润是否匹配？'],
  竞争格局: ['行业竞争格局发生了哪些变化？', '海外或新业务产能有哪些进展？'],
  风险排查: ['近期有哪些重大风险披露？', '应收账款、存货与现金流有哪些隐患？'],
};
export const sections: Record<string, string> = {
  summary: '核心判断',
  key_findings: '核心发现与已核实事实',
  questions: '逐问题核查',
  gaps: '关键风险与待核对',
  evidence_refs: '编号来源清单',
};
const labels: Record<string, string> = {
  ...sources,
  ...limits,
  quick: '快查',
  deep: '深度',
  custom: '自定义',
  official_disclosure: '法定披露',
  media_news: '媒体快讯',
  public_web: '公开网页',
  market_data: '公开行情',
  financial_metric: '财务指标',
  unsafe_address: '来源地址未通过安全校验',
  fetch_failed: '原件获取失败',
  unverified_attachment: '附件来源未核实',
  issuer_mismatch: '发行人不一致',
  revision_after_cutoff: '修订晚于截止时点',
  started: '已开始',
  retry: '等待重试',
  queued: '排队中',
  plan: '制定计划',
  gather: '收集证据',
  reflect: '反思核验',
  report: '撰写研报',
  follow: '补查',
  counter_evidence: '查找反证',
  verify: '核验',
  archive: '归档',
  pending: '等待执行',
  running: '运行中',
  cancelled: '已停止',
  succeeded: '已完成',
  failed: '执行失败',
  partial: '部分完成（含缺口）',
  complete: '完整交付',
  budget_exhausted: '步数或时长预算已用完，请重新发起研究',
  daily_limit_exceeded: '今日研究次数已达上限，请明天再试',
  zero_evidence: '无有效公开证据，已按护栏拒答，未生成报告',
  sufficient_evidence: '证据已满足要求',
  source_gap: '部分来源缺失',
  duplicate_question: '问题重复',
  conflicted: '反证或结论冲突',
  unavailable: '无法交叉核验',
  consistent: '核验一致',
  answered: '已回答',
  unanswered: '未回答',
  partially_answered: '部分回答',
  missing_cell: '未定位原表单元格',
  empty_or_scanned: '原件为空或扫描件',
  revenue: '营业收入',
  net_profit: '净利润',
  operating_cash_flow: '经营现金流',
  operating_cost: '营业成本',
  equity: '股东权益',
  timeout: '执行超时',
  source_error: '来源异常',
  invalid_symbol: '仅支持 A 股个股深度研究，请重新选择标的',
  ambiguous_symbol: '匹配到多个标的，请从候选中明确选择',
  invalid_plan: '研究参数不完整，请检查标的与问题',
  not_failed: '该任务不是失败状态，无需重试',
  depth_not_allowed: '当前研究档位未开启自动直跑',
  task_already_finished: '任务已结束，请前往报告继续研究',
};
export function label(key?: string, fallback = '未提供') {
  if (!key) return fallback;
  const normalized = key.trim().toLowerCase();
  return Object.hasOwn(labels, normalized) ? labels[normalized] : fallback;
}
export function gapText(value: string) {
  return label(value, /^[a-z_]+$/i.test(value) ? '资料获取受限' : value);
}
export function shanghai(value?: string) {
  if (!value) return '未提供';
  const date = new Date(value);
  return Number.isFinite(+date) ? new Date(+date + 28800000).toISOString().slice(0, 19).replace('T', ' ') : value;
}
export type Security = { symbol: string; name?: string };
export type ResearchDepth = 'quick' | 'deep';
export interface Task {
  source_channel?: string;
  as_of?: string;
  task_id: string;
  symbol: string;
  depth?: string;
  status: string;
  stage: string;
  report_id?: string;
  remaining_questions?: string[];
  cancel_requested_at?: string;
  error_code?: string;
  error_message?: string;
  stop_reason?: string;
  source_count?: number;
  created_at?: string;
  supplement_version: number;
  supplements?: string[];
  remaining?: Record<string, number | string>;
  steps?: {
    phase: string;
    status: string;
    question: string;
    source_scope: string;
    detail: { count?: number; error?: string };
  }[];
}
export const active = (t: Task) => ['pending', 'running'].includes(t.status);
export type Cell = {
  table: string;
  row: string;
  columns: string[];
  unit: string;
  period?: number;
  current: string;
  prior: string;
  header_page?: number;
};
export type Evidence = {
  evidence_id: string;
  title: string;
  source_url: string;
  document_id?: string;
  cell?: Cell | null;
  source_category?: string;
  page_number?: number;
  paragraph_index?: number;
  published_at?: string;
  published_precision?: string;
  retrieved_at?: string;
  report_period?: string;
  content_sha256?: string;
  content_version?: string;
};
export type Fact = {
  fact: string;
  evidence_id: string;
  excerpt?: string;
  inputs?: { period: string; observed_at: string; valuation_date?: string; values: Record<string, string> }[];
};
export type Report = {
  open_questions?: string[];
  id: string;
  symbol: string;
  as_of: string;
  created_at: string;
  delivery_status: string;
  summary: string;
  markdown_report?: string;
  stop_reason?: string;
  parent_report_id?: string;
  scope?: string[];
  facts?: Fact[];
  key_findings?: Fact[];
  evidence_refs: Evidence[];
  questions?: {
    question: string;
    status: string;
    crosscheck?: string;
    evidence_ids?: string[];
    required?: string;
    authorized?: boolean;
  }[];
  gaps?: string[];
  unavailable_sources?: string[];
  interpretations?: string[];
  hypotheses?: string[];
};
export type CompareResult = {
  has_previous: boolean;
  current_report_id: string;
  previous_report_id: string | null;
  symbol: string;
  current_as_of?: string;
  previous_as_of?: string;
  comparison_summary: string;
  conclusion_changes: string[];
  metric_changes: string[];
  new_sources: { title: string; source_url: string; published_at?: string | null }[];
  mode: 'llm' | 'deterministic' | 'none';
};
const normalize = (s: string) => s.trim().replace(/\s+/g, ' ');
export function facts(r: Report) {
  const unique = new Map<string, Fact>();
  for (const f of [...(r.key_findings ?? []), ...(r.facts ?? [])])
    unique.set(JSON.stringify([normalize(f.fact)]), f);
  return [...unique.values()];
}
export function external(url?: string) {
  if (!url) return undefined;
  try {
    const u = new URL(url);
    if (['https:', 'http:'].includes(u.protocol)) return u.href;
  } catch {
    /* 无可用外链 */
  }
}
