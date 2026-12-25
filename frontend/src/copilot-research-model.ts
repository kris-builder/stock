export const sources: Record<string, string> = {
  get_market_snapshot: '行情',
  get_financial_metrics: '财务指标',
  search_announcements: '公告',
  get_market_news: '新闻快讯',
  public_web_search: '公开网页搜索',
};
export const limits: Record<string, string> = {
  max_steps: '步数',
  max_searches: '检索次数',
  max_model_calls: '模型调用次数',
  max_tokens: '词元数',
  max_duration_seconds: '时长（秒）',
  max_cost_usd: '费用（美元）',
};
export const presets: Record<string, string[]> = {
  全面研究: ['近期行情和成交如何？', '营收、利润与现金流如何变化？', '重大披露'],
  财务质量: ['营收和毛利如何变化？', '经营现金流与利润是否背离？'],
  竞争格局: ['竞争格局发生了哪些变化？', '海外产能有哪些进展？'],
  风险排查: ['有哪些重大风险披露？', '应收与存货有哪些风险？'],
};
export const sections: Record<string, string> = {
  summary: '摘要',
  hypothesis_updates: '假设更新',
  key_findings: '核心发现与已核实事实',
  questions: '逐问题核查',
  gaps: '缺口与受限来源',
  evidence_refs: '证据来源',
};
const labels: Record<string, string> = {
  ...sources,
  ...limits,
  quick: '快速',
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
  budget_exhausted: '预算耗尽，请新建计划调整预算',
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
};
export function label(key?: string, fallback = '未提供') {
  return key && Object.hasOwn(labels, key) ? labels[key] : fallback;
}
export function gapText(value: string) {
  return label(value, /^[a-z_]+$/i.test(value) ? '资料获取受限' : value);
}
export function shanghai(value?: string) {
  if (!value) return '未提供';
  const date = new Date(value);
  return Number.isFinite(+date) ? new Date(+date + 28800000).toISOString().slice(0, 19).replace('T', ' ') : value;
}
export function cutoff(local: string) {
  return local + (local.length === 16 ? ':00' : '') + '+08:00';
}
export type Security = { symbol: string; name?: string };
export type Budget = Record<string, number>;
export interface Plan extends Security {
  id: string;
  version: number;
  depth: string;
  as_of: string;
  objective: string;
  questions: string[];
  focus_areas: string[];
  scope: string[];
  effective_budget: Budget;
  pricing?: string;
  parent_report_id?: string;
}
export interface Task {
  source_channel?: string;
  as_of?: string;
  task_id: string;
  symbol: string;
  status: string;
  stage: string;
  report_id?: string;
  remaining_questions?: string[];
  cancel_requested_at?: string;
  error_code?: string;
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
  cell?: Cell;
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
  hypothesis_updates?: import('./copilot-personal').Update[];
  id: string;
  symbol: string;
  as_of: string;
  created_at: string;
  delivery_status: string;
  summary: string;
  stop_reason?: string;
  parent_report_id?: string;
  scope?: string[];
  facts?: Fact[];
  key_findings?: Fact[];
  evidence_refs: Evidence[];
  questions: {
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
const normalize = (s: string) => s.trim().replace(/\s+/g, ' ');
export function facts(r: Report) {
  const unique = new Map<string, Fact>();
  for (const f of [...(r.key_findings ?? []), ...(r.facts ?? [])])
    unique.set(JSON.stringify([normalize(f.fact)]), f);
  return [...unique.values()];
}
export function branches(r: Report, list: Report[]) {
  return list.filter(
    (x) =>
      x.id !== r.id &&
      (x.parent_report_id === r.id || (!!r.parent_report_id && x.parent_report_id === r.parent_report_id)),
  );
}
function identity(r: Report, f: Fact) {
  const ref = r.evidence_refs.find((x) => x.evidence_id === f.evidence_id);
  const c = ref?.cell;
  const key = c
    ? [r.symbol, ref?.report_period ?? c.period, c.table, c.row, c.columns, c.unit]
    : [r.symbol, normalize(f.fact)];
  const source = ref && [
    ref.content_sha256 || ref.document_id || ref.source_url,
    ref.content_sha256 ? null : ref.content_version,
    ref.page_number,
    ref.paragraph_index,
  ];
  return {
    key: JSON.stringify(key),
    source: JSON.stringify(source),
    text: f.fact,
    value: c ? [c.current, c.prior].join(' / ') + ' ' + c.unit : normalize(f.fact),
    row: c?.row,
  };
}
function basis(r: Report) {
  const set = (a: unknown[]) => [...new Set(a.filter(Boolean))].sort();
  return JSON.stringify([
    r.as_of,
    set(r.evidence_refs.map((e) => e.report_period ?? e.cell?.period)),
    set(r.scope ?? r.questions.map((q) => [q.required, q.authorized].join(':'))),
    set(r.evidence_refs.map((e) => e.source_category)),
  ]);
}
export function compareReports(parent: Report, current: Report) {
  const before = facts(parent).map((f) => identity(parent, f));
  const after = facts(current).map((f) => identity(current, f));
  const changes: string[] = [],
    sources: string[] = [],
    left: string[] = [],
    right: string[] = [];
  for (const a of before) {
    const matches = after.filter((b) => a.key === b.key);
    if (matches.length !== 1 || before.filter((b) => b.key === a.key).length !== 1) {
      left.push(a.text);
      continue;
    }
    const b = matches[0];
    if (a.value !== b.value) changes.push(a.row + '：' + a.value + ' → ' + b.value);
    if (a.source !== b.source) sources.push(b.text);
  }
  for (const b of after) {
    if (before.filter((a) => a.key === b.key).length !== 1 || after.filter((a) => a.key === b.key).length !== 1)
      right.push(b.text);
  }
  const questions = parent.questions.map((q) => {
    const next = current.questions.find((x) => normalize(x.question) === normalize(q.question));
    return (
      q.question +
      ' · ' +
      (!next
        ? '本版未覆盖'
        : q.status !== 'answered' && next.status === 'answered'
          ? '缺口已解决'
          : label(q.status) + ' → ' + label(next.status))
    );
  });
  for (const q of current.questions)
    if (!parent.questions.some((p) => normalize(p.question) === normalize(q.question)))
      questions.push(q.question + ' · 本版新增问题 · ' + label(q.status));
  return { different: basis(parent) !== basis(current), changes, sources, left, right, questions };
}
export function followQuestion(r: Report, ref?: Evidence, question?: string) {
  const c = ref?.cell;
  if (c)
    return (
      r.symbol +
      ' ' +
      (c.period ?? ref?.report_period ?? c.columns[0]) +
      ' 年报原表中，' +
      c.table +
      '的' +
      c.row +
      '（单位：' +
      c.unit +
      '）在第' +
      ref?.page_number +
      '页的本期与上期金额分别是多少？'
    );
  const subject = question ?? r.questions[0]?.question ?? '有哪些重大披露需要核对？';
  return (
    (subject.startsWith(r.symbol) ? '' : r.symbol + ' ') +
    subject.replace(/ 请补查可核实的来源与反证。$/, '') +
    ' 请补查可核实的来源与反证。'
  );
}
export function external(url: string) {
  try {
    const u = new URL(url);
    if (['https:', 'http:'].includes(u.protocol)) return u.href;
  } catch {
    /* 无可用外链 */
  }
}
