import { useEffect, useState } from 'react';
import { ApiError } from './api';
import {
  active,
  gapText,
  label,
  shanghai,
  type Plan,
  type Report,
  type Security,
  type Task,
} from './copilot-research-model';
import { useRequest, useWrite, type Props, type Target } from './copilot-research-common';
import { Editor, type Follow } from './copilot-research-editor';
import { Reader, Stamp } from './copilot-research-report';
import type { Monitor } from './copilot-research-monitor';
import './copilot-stock-research.css';

export { researchUrl, type Target } from './copilot-research-common';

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
      const list = await api.research<{ items: Task[] }>(
        'tasks?symbol=' + encodeURIComponent(t!.symbol) + '&limit=20',
      );
      const row = list.items.find((x) => x.task_id === t!.task_id);
      if (!row || !row.supplements) throw Error();
      if (
        row.supplement_version > pending.version &&
        row.supplements.slice(pending.version).includes(pending.question)
      ) {
        setQuestion('');
        say('补充已入队');
      } else say('暂未查到该补充，可手动按原请求重试。');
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
      if (e instanceof ApiError && e.body.code === 'TASK_ALREADY_FINISHED')
        say('任务已结束，可前往报告继续研究。');
      else if (e instanceof ApiError && e.status < 500 && e.status !== 408) throw e;
      else await reconcile(pending);
    }
    refresh();
  }
  const steps = t.steps ?? [],
    last = steps.at(-1),
    remaining = t.remaining;
  return (
    <section className="cp-paper cp-stack">
      <h2>
        {t.symbol} · {active(t) && t.cancel_requested_at ? '正在安全停止…' : label(t.status)}
      </h2>
      {reconnect}
      <div className="cp-actions">
        {['queued', 'plan', 'gather', 'follow', 'counter_evidence', 'verify', 'archive'].map((k) => (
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
      {remaining && (
        <p className="sr-note">
          剩余预算 · {remaining.steps} 步 / 检索 {remaining.searches} 次 /{' '}
          {remaining.duration_seconds == null ? '—' : Math.floor(Number(remaining.duration_seconds))} 秒 /{' '}
          {remaining.cost_usd} 美元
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
        <div>
          <p>{label(t.error_code || t.stop_reason, '研究未完成，请重试或新建计划。')}</p>
          <p>重试沿用原剩余预算与总截止时点。</p>
          <button
            disabled={busy}
            onClick={() =>
              run(async () => {
                const next = await api.writeResearch<Task>(path + 'retry', {});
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
        <div>
          <h3>{label(result.data.delivery_status)}</h3>
          <p>{label(result.data.stop_reason)}</p>
          <button className="cp-primary" onClick={() => open({ report: t.report_id })}>
            查看报告
          </button>
        </div>
      )}
    </section>
  );
}
const tabs = { new: '新建研究', plans: '草案箱', tasks: '任务列表', reports: '报告库' };
type LibraryTab = Exclude<keyof typeof tabs, 'new'>;
function Library({ api, open, tab, watch }: Props & { tab: LibraryTab; watch: Monitor['watch'] }) {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [params, setParams] = useState('');
  const query = new URLSearchParams(params);
  query.set('page', String(page));
  query.set('limit', '20');
  const { data, feedback } = useRequest<{ items: (Plan | Task | Report)[] }>(api, tab + '?' + query);
  useEffect(() => {
    if (data && tab === 'tasks') watch((data.items as Task[]).filter(active).map((t) => t.task_id));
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
      {tab === 'reports' && <p>日期按上海时间的报告生成日筛选。每份报告按生成时间与父子关系区分版本。</p>}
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
        ) : 'version' in x ? (
          <article key={x.id}>
            <strong>
              {x.symbol} · {x.objective} · v{x.version}
            </strong>
            <p>{x.scope.map((s) => label(s)).join(' · ')}</p>
            {x.scope.includes('public_web_search') && (
              <p className="sr-alert">已授权公开网页搜索，请在启动前确认</p>
            )}{' '}
            · 截止 {shanghai(x.as_of)}
            <button onClick={() => open({ plan: x.id })}>打开草案</button>
          </article>
        ) : (
          <article key={x.id}>
            <h3>
              {x.symbol} · {label(x.delivery_status)} · {x.parent_report_id ? '续研版' : '原始报告'}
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
}: Props & { target: Target; seed?: Security; monitor: Monitor }) {
  const [tab, setTab] = useState<keyof typeof tabs>(target.tab || 'new');
  const [reset, setReset] = useState(0);
  const [copy, setCopy] = useState<Plan>();
  const [follow, setFollow] = useState<Follow>();
  const plan = useRequest<Plan>(api, target.plan ? 'plans/' + encodeURIComponent(target.plan) : undefined);
  const props = { api, open };
  function go(next: keyof typeof tabs) {
    setFollow(undefined);
    setCopy(undefined);
    setTab(next);
    setReset((n) => n + 1);
    if (seed || target.task || target.report || target.plan) open({ tab: next });
  }
  return (
    <div className="sr cp-stack">
      <div className="cp-actions">
        {(Object.keys(tabs) as (keyof typeof tabs)[]).map((k) => (
          <button
            key={k}
            aria-pressed={!target.task && !target.report && !target.plan && tab === k}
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
      ) : target.report && !follow ? (
        <Reader
          {...props}
          id={target.report}
          section={target.section}
          follow={(v) => {
            setFollow(v);
            document.querySelector('main')?.scrollIntoView?.();
          }}
        />
      ) : target.plan && !plan.data ? (
        plan.feedback
      ) : tab === 'new' ? (
        <Editor
          key={copy ? 'copy' : reset}
          {...props}
          initial={copy ? undefined : plan.data}
          copy={copy}
          follow={follow}
          seed={seed}
          duplicate={setCopy}
          cancel={() => {
            if (follow) setFollow(undefined);
            else go('plans');
          }}
        />
      ) : (
        <Library key={tab} {...props} tab={tab} watch={monitor.watch} />
      )}
    </div>
  );
}
