import { useCallback, useEffect, useState } from 'react';
import { ApiError } from './api';
import type { SymbolListing } from './copilot-contract';
import { useCopilotLoad } from './copilot-ui';
import {
  active,
  defaultScope,
  gapText,
  label,
  presets,
  shanghai,
  sources,
  type Report,
  type ResearchDepth,
  type Security,
  type Task,
} from './copilot-research-model';
import { useRequest, useWrite, type Props, type Target } from './copilot-research-common';
import { Reader, Stamp } from './copilot-research-report';
import type { Monitor } from './copilot-research-monitor';
import './copilot-stock-research.css';

export { researchUrl, type Target } from './copilot-research-common';

function QuickLaunch({
  api,
  open,
  seed,
  monitor,
}: Props & { seed?: Security; monitor: Monitor }) {
  const [query, setQuery] = useState(seed ? `${seed.name ?? ''} ${seed.symbol}`.trim() : '');
  const [chosen, setChosen] = useState<Security | undefined>(seed);
  const [ambiguous, setAmbiguous] = useState<SymbolListing[]>([]);
  const [question, setQuestion] = useState('');
  const [depth, setDepth] = useState<ResearchDepth>('quick');
  const [scope, setScope] = useState<string[]>(defaultScope);
  const { run, busy, say, feedback } = useWrite();

  const searchTerm = chosen ? '' : query.trim();
  const lookup = useCallback((signal: AbortSignal) => api.search(searchTerm, signal), [api, searchTerm]);
  const matches = useCopilotLoad(searchTerm ? lookup : null, 180);

  function selectStock(item: Pick<SymbolListing, 'symbol' | 'name'>) {
    setChosen({ symbol: item.symbol, name: item.name });
    setQuery(`${item.name} ${item.symbol}`);
    setAmbiguous([]);
    say('');
  }

  function toggleSource(key: string) {
    setScope((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));
  }

  async function launch() {
    const symbol = (chosen?.symbol || query.trim()).trim();
    if (!symbol) {
      say('请先输入或选择要研究的 A 股标的。');
      return;
    }
    if (!scope.length) {
      say('请至少勾选一项数据来源。');
      return;
    }
    const trimmed = question.trim();
    const payload = {
      symbol,
      objective: trimmed ? trimmed.slice(0, 1000) : '全面研究',
      ...(trimmed ? { questions: [trimmed.slice(0, 1000)] } : {}),
      depth,
      scope,
    };
    try {
      const started = await api.writeResearch<{ task_id: string }>('start', payload);
      monitor.watch([started.task_id]);
      open({ task: started.task_id });
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.body.code === 'AMBIGUOUS_SYMBOL') {
        const candidates = Array.isArray(e.details?.candidates)
          ? (e.details.candidates as SymbolListing[])
          : [];
        setAmbiguous(candidates);
        say('匹配到多个标的，请从下方候选中选择一只 A 股个股。');
        return;
      }
      throw e;
    }
  }

  const candidateList = ambiguous.length ? ambiguous : (matches?.data?.items ?? []);

  return (
    <section className="cp-paper cp-stack" aria-label="一键发起研究">
      <h2>一键发起个股研究</h2>
      <form
        className="cp-stack"
        onSubmit={(e) => {
          e.preventDefault();
          void run(launch);
        }}
      >
        <div>
          <label htmlFor="sr-symbol">选择股票（A 股个股）</label>
          <input
            id="sr-symbol"
            aria-label="证券代码或名称"
            value={query}
            placeholder="输入股票代码、简称或拼音，例如 300750 / 宁德时代"
            onChange={(e) => {
              setQuery(e.target.value);
              setChosen(undefined);
              setAmbiguous([]);
            }}
          />
          {chosen && (
            <p className="cp-meta">
              已选 {chosen.name ? `${chosen.name} ` : ''}
              {chosen.symbol}
            </p>
          )}
          {candidateList.length > 0 && !chosen && (
            <div className="cp-actions" role="listbox" aria-label="候选标的">
              {candidateList.map((item) => (
                <button
                  type="button"
                  key={item.symbol}
                  disabled={item.asset_type !== 'stock'}
                  onClick={() => selectStock(item)}
                >
                  {item.name} {item.symbol} · {item.asset_type === 'stock' ? 'A 股' : '仅支持 A 股个股'}
                </button>
              ))}
            </div>
          )}
        </div>

        <div>
          <label htmlFor="sr-question">一句话研究问题（可选，留空默认全面研究）</label>
          <textarea
            id="sr-question"
            aria-label="研究问题"
            rows={2}
            value={question}
            placeholder="例如：最新财报营收与经营现金流是否匹配？有哪些核心风险？"
            onChange={(e) => setQuestion(e.target.value)}
          />
          <div className="cp-actions" aria-label="常用研究方向">
            {Object.entries(presets).map(([name, qs]) => (
              <button
                type="button"
                key={name}
                className="cp-chip"
                onClick={() => setQuestion(qs.join(' '))}
              >
                {name}
              </button>
            ))}
          </div>
        </div>

        <div className="cp-actions" role="group" aria-label="研究档位">
          <span>研究档位</span>
          <button
            type="button"
            aria-pressed={depth === 'quick'}
            onClick={() => setDepth('quick')}
          >
            快查（quick · 3 步 / 约 3 分钟）
          </button>
          <button
            type="button"
            aria-pressed={depth === 'deep'}
            onClick={() => setDepth('deep')}
          >
            深度（deep · 6 步 / 约 7 分钟）
          </button>
        </div>

        <details>
          <summary>数据来源选项（已选 {scope.length} 项）</summary>
          <div className="cp-actions">
            {Object.entries(sources).map(([key, title]) => (
              <label key={key}>
                <input
                  type="checkbox"
                  value={key}
                  checked={scope.includes(key)}
                  onChange={() => toggleSource(key)}
                />{' '}
                {title}
              </label>
            ))}
          </div>
        </details>

        {feedback}
        <div>
          <button className="cp-primary" disabled={busy}>
            {busy ? '正在启动…' : '一键开始研究'}
          </button>
        </div>
      </form>
    </section>
  );
}

function Progress({ api, open, monitor }: Props & { monitor: Monitor }) {
  const { task: t, refresh, offline, missing } = monitor;
  const [question, setQuestion] = useState('');
  const [uncertain, setUncertain] = useState<{ version: number; question: string }>();
  const { run, busy, say, feedback } = useWrite();
  const result = useRequest<Report>(
    api,
    t?.status === 'succeeded' && t.report_id ? 'reports/' + encodeURIComponent(t.report_id) : undefined,
  );
  const reconnect = offline && (
    <p className="sr-alert">
      连接中断，自动重连中 <button onClick={refresh}>立即重试</button>
    </p>
  );
  if (missing) return <p role="alert">任务不存在或无权访问，请返回任务列表。</p>;
  if (!t) return reconnect || <p>正在恢复任务…</p>;
  const path = 'tasks/' + encodeURIComponent(t.task_id) + '/';

  async function reconcile(pending: { version: number; question: string }) {
    setUncertain(pending);
    try {
      const row = await api.research<Task>('tasks/' + encodeURIComponent(t!.task_id));
      if (!row || !row.supplements) throw new Error();
      if (
        row.supplement_version > pending.version &&
        row.supplements.slice(pending.version).includes(pending.question)
      ) {
        setQuestion('');
        say('补充已入队');
      } else {
        say('暂未查到该补充，可手动按原请求重试。');
      }
      setUncertain(undefined);
    } catch {
      say('补充结果待核对，请恢复连接后重新核对。');
    }
  }

  async function supplement() {
    const pending = { version: t!.supplement_version, question: question.trim() };
    try {
      await api.writeResearch(path + 'supplements', { question: pending.question });
      setQuestion('');
      say('补充已入队');
    } catch (e) {
      if (e instanceof ApiError && e.body.code.toLowerCase() === 'task_already_finished') {
        say('任务已结束，可前往报告继续研究。');
      } else if (e instanceof ApiError && e.status < 500 && e.status !== 408) {
        throw e;
      } else {
        await reconcile(pending);
      }
    }
    refresh();
  }

  const steps = t.steps ?? [];
  const last = steps.at(-1);
  const remaining = t.remaining;

  return (
    <section className="cp-paper cp-stack">
      <h2>
        {t.symbol} · {active(t) && t.cancel_requested_at ? '正在安全停止…' : label(t.status)}
      </h2>
      {reconnect}
      <div className="cp-actions">
        {['queued', 'gather', 'reflect', 'report', 'archive'].map((k) => (
          <span className="cp-badge" aria-current={t.stage === k ? 'step' : undefined} key={k}>
            {label(k)}
          </span>
        ))}
      </div>
      {active(t) && <p>当前阶段 · {label(t.stage, '等待进度更新')}</p>}
      <p>
        已完成 {steps.filter((s) => s.status === 'succeeded').length} 步 · 去重来源链接数 {t.source_count ?? '—'}
      </p>
      {last && (
        <p>
          最近步骤 · {label(last.phase)} · {last.question} · 命中 {last.detail.count ?? 0} 条
        </p>
      )}
      <div>
        <h3>待查问题</h3>
        {t.remaining_questions?.length ? t.remaining_questions.map((q, i) => <p key={i}>{gapText(q)}</p>) : '暂无'}
      </div>
      {remaining && (remaining.steps != null || remaining.duration_seconds != null) && (
        <p className="sr-note">
          剩余预算 · {remaining.steps ?? '—'} 步 /{' '}
          {remaining.duration_seconds == null ? '—' : Math.floor(Number(remaining.duration_seconds))} 秒
        </p>
      )}
      <details>
        <summary>全部步骤（{steps.length}）</summary>
        {steps.map((s, i) => (
          <p key={i}>
            {label(s.phase)} · {s.question} · {label(s.source_scope)} · {label(s.status)} · 命中{' '}
            {s.detail.count ?? 0} 条
          </p>
        ))}
      </details>
      {feedback}
      {active(t) && !t.cancel_requested_at && (
        <div className="cp-actions">
          <input
            aria-label="补充要求"
            value={question}
            disabled={busy || !!uncertain}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="追加待查问题"
          />
          {uncertain ? (
            <button disabled={busy} onClick={() => run(() => reconcile(uncertain))}>
              重新核对
            </button>
          ) : (
            <button disabled={busy || !question.trim()} onClick={() => run(supplement)}>
              提交补充
            </button>
          )}
          <button
            disabled={busy}
            onClick={() =>
              run(async () => {
                await api.writeResearch(path + 'cancel', {});
                refresh();
              })
            }
          >
            停止研究
          </button>
        </div>
      )}
      {t.status === 'failed' && (
        <div className="cp-stack">
          <p className="sr-alert">
            {label(t.error_code || t.stop_reason, '研究未完成，请重试或重新发起研究。')}
          </p>
          <button
            disabled={busy}
            onClick={() =>
              run(async () => {
                const next = await api.writeResearch<Task>(path + 'retry', {});
                monitor.watch([next.task_id]);
                open({ task: next.task_id });
              })
            }
          >
            重试任务
          </button>
        </div>
      )}
      {result.feedback}
      {result.data && (
        <div className="cp-stack">
          <h3>{label(result.data.delivery_status)}</h3>
          <p>{result.data.summary}</p>
          <button className="cp-primary" onClick={() => open({ report: t.report_id })}>
            查看报告
          </button>
        </div>
      )}
    </section>
  );
}

const tabs = { new: '新建研究', tasks: '任务列表', reports: '报告库' } as const;
type LibraryTab = Exclude<keyof typeof tabs, 'new'>;

function Library({ api, open, tab, watch }: Props & { tab: LibraryTab; watch: Monitor['watch'] }) {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [params, setParams] = useState('');
  const query = new URLSearchParams(params);
  query.set('page', String(page));
  query.set('limit', '20');
  const { data, feedback } = useRequest<{ items: (Task | Report)[] }>(api, tab + '?' + query);

  useEffect(() => {
    if (data && tab === 'tasks') {
      watch((data.items as Task[]).filter(active).map((t) => t.task_id));
    }
  }, [data, watch, tab]);

  function field(k: string, title: string, type = 'text') {
    return (
      <label>
        {title}
        <input
          aria-label={title}
          type={type}
          value={filters[k] ?? ''}
          onChange={(e) => setFilters({ ...filters, [k]: e.target.value })}
        />
      </label>
    );
  }

  return (
    <section className="cp-paper cp-stack">
      <h2>{tabs[tab]}</h2>
      {tab === 'reports' && <p className="cp-meta">日期按上海时间的报告生成日筛选。</p>}
      <form
        className="cp-actions"
        onSubmit={(e) => {
          e.preventDefault();
          setPage(1);
          setParams(
            new URLSearchParams(
              Object.entries(filters)
                .filter(([, v]) => v.trim())
                .map(([k, v]) => [k, k === 'symbol' ? v.trim().toUpperCase() : v]),
            ).toString(),
          );
        }}
      >
        {field('symbol', '标的代码（含交易所）')}
        {tab === 'reports' && (
          <>
            {field('from_date', '起始日', 'date')}
            {field('to_date', '结束日', 'date')}
          </>
        )}
        {tab === 'tasks' && (
          <select aria-label="任务状态" onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
            <option value="">全部状态</option>
            {['pending', 'running', 'succeeded', 'failed', 'cancelled'].map((k) => (
              <option key={k} value={k}>
                {label(k)}
              </option>
            ))}
          </select>
        )}
        <button>查询</button>
      </form>
      {feedback}
      {data && !data.items.length && <p>暂无记录，可调整筛选条件或新建研究。</p>}
      {data?.items.map((x) =>
        'task_id' in x && 'status' in x ? (
          <article key={x.task_id}>
            <button onClick={() => open({ task: x.task_id })}>
              {x.symbol} · {label(x.status)} · {shanghai(x.created_at)}
            </button>
          </article>
        ) : (
          <article key={x.id}>
            <h3>
              {x.symbol} · {label(x.delivery_status)}
            </h3>
            <Stamp report={x} />
            <p>{x.summary}</p>
            <button onClick={() => open({ report: x.id })}>阅读报告</button>
          </article>
        ),
      )}
      <div className="cp-actions">
        <button disabled={page === 1} onClick={() => setPage(page - 1)}>
          上一页
        </button>
        第 {page} 页
        <button disabled={data?.items.length !== 20} onClick={() => setPage(page + 1)}>
          下一页
        </button>
      </div>
    </section>
  );
}

export function StockResearch({
  api,
  open,
  target,
  seed,
  monitor,
  onChatWithReport,
}: Props & {
  target: Target;
  seed?: Security;
  monitor: Monitor;
  onChatWithReport?: (report: Report) => void;
}) {
  const [tab, setTab] = useState<keyof typeof tabs>(target.tab || 'new');
  const [reset, setReset] = useState(0);
  const props = { api, open };

  function go(next: keyof typeof tabs) {
    setTab(next);
    setReset((n) => n + 1);
    if (seed || target.task || target.report) open({ tab: next });
  }

  return (
    <div className="sr cp-stack">
      <div className="cp-actions">
        {(Object.keys(tabs) as (keyof typeof tabs)[]).map((k) => (
          <button
            key={k}
            aria-pressed={!target.task && !target.report && tab === k}
            onClick={() => go(k)}
          >
            {tabs[k]}
          </button>
        ))}
      </div>
      {!target.task && monitor.watched.size > 0 && (
        <div className="cp-actions">
          监视中
          {[...monitor.watched].map((id) => (
            <button key={id} onClick={() => open({ task: id })}>
              恢复任务 · {id.slice(-8)}
            </button>
          ))}
        </div>
      )}
      {target.task ? (
        <Progress {...props} monitor={monitor} />
      ) : target.report ? (
        <Reader
          {...props}
          id={target.report}
          section={target.section}
          onChatWithReport={onChatWithReport}
        />
      ) : tab === 'new' ? (
        <QuickLaunch key={reset} {...props} seed={seed} monitor={monitor} />
      ) : (
        <Library key={tab} {...props} tab={tab} watch={monitor.watch} />
      )}
    </div>
  );
}
export default StockResearch;
