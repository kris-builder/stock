import { useEffect, useState } from 'react';
import type { CopilotApi } from './copilot-api';
import type { Report } from './copilot-research-model';
import type { Target } from './copilot-research-common';
import { label } from './copilot-research-model';
import { ApiError } from './api';

export const tabs = {
  memory: '个人记忆',
  goals: '目标与任务',
  artifacts: '产物与报告',
  notifications: '主动提醒',
};
export type Hub = keyof typeof tabs;
export type Update = {
  hypothesis: string;
  evidence_ids?: string[];
  status: 'supported' | 'weakened' | 'uncertain';
  prior_view: string;
  new_evidence_summary: string;
  reason: string;
  next_checks: string[];
};
type Props = { api: CopilotApi; open: (target: Target) => void };
type Preferences = { enabled?: boolean; quiet_start?: string; quiet_end?: string; daily_limit?: number };
type Goal = {
  id: string;
  title: string;
  version: number;
  status: string;
  auth_scope?: { level: number; authorized: boolean };
  latest_report_id?: string;
  origin_report_id?: string;
  schedule_spec?: { interval_seconds?: number };
  task_payload?: {
    symbol: string;
    event_types?: string[];
    budget?: { max_cost_usd: number };
    anomaly_pct_threshold: number;
    volume_ratio_threshold: number;
  };
  notification_prefs?: Preferences;
  next_run_at?: string;
  sync_error?: string;
  last_sync_at?: string;
};
type Memory = {
  id: string;
  kind: string;
  content: string;
  version: number;
  status: string;
  base_version?: number;
};
type Preview = { content: string; expected_version: number; base_version: number };
type Notice = {
  id: string;
  title: string;
  summary: string;
  report_id: string;
  parent_report_id: string;
  read_at?: string;
  payload_json: { hypothesis_updates?: Update[]; evidence_refs?: { title: string; published_at: string }[] };
};
type Task = { id: string; task_type: string; status: string; result_ref_json?: { artifact_id?: string } };
type Artifact = { task_id: string; report_id?: string; summary: string; symbol?: string };
type List<T> = { items: T[] };
const local = (s?: string) =>
  s ? new Date(s).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '暂无';
const feedback = (e: unknown) =>
  e instanceof ApiError && e.status === 409
    ? '内容已变更，请刷新后核对再提交'
    : e instanceof Error
      ? e.message
      : '请求失败，请重试';

export function Updates({ items }: { items?: Update[] }) {
  return (
    <>
      {items?.map((u, i) => (
        <article className="cp-update" key={i}>
          <h3>
            {{ supported: '获支持', weakened: '被削弱', uncertain: '仍存疑' }[u.status]} · {u.hypothesis}
          </h3>
          <p>原来怎么看 · {u.prior_view}</p>
          <p>新证据 · {u.new_evidence_summary}</p>
          <p>变化原因 · {u.reason}</p>
          <p>待核实 · {u.next_checks.join('、')}</p>
        </article>
      ))}
    </>
  );
}

function NotificationFields({ prefs = {} }: { prefs?: Preferences }) {
  return (
    <>
      {' '}
      <label>
        <input type="checkbox" name="notify" defaultChecked={prefs.enabled ?? true} />
        重要变化站内提醒
      </label>
      <label>
        静默开始
        <input name="start" type="time" required defaultValue={prefs.quiet_start ?? '22:00'} />
      </label>
      <label>
        静默结束
        <input name="end" type="time" required defaultValue={prefs.quiet_end ?? '08:00'} />
      </label>
      <label>
        每日最多
        <input name="quota" type="number" min="0" max="3" required defaultValue={prefs.daily_limit ?? 3} />
      </label>
    </>
  );
}

function readPrefs(f: FormData) {
  return {
    enabled: f.has('notify'),
    quiet_start: f.get('start'),
    quiet_end: f.get('end'),
    daily_limit: Number(f.get('quota')),
  };
}

export function WatchPanel({ api, report: r }: { api: CopilotApi; report: Report }) {
  const [show, setShow] = useState(false),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState('');
  const [saved, setSaved] = useState(false);
  const [metric, setMetric] = useState(
    r.evidence_refs.some((e) => e.cell) || r.questions.some((q) => q.question.includes('现金流'))
      ? 'operating_cashflow'
      : 'close',
  );
  const units: Record<string, string> = {
    close: '元',
    volume_ratio: '倍',
    pct_chg: '%',
    operating_cashflow: '千元',
  };
  return (
    <div className="cp-personal">
      <button type="button" disabled={saved} aria-expanded={show} onClick={() => setShow(!show)}>
        持续跟踪
      </button>
      {show && (
        <form
          className="cp-watch"
          onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const hypothesis = String(f.get('view') || '').trim();
            const event_types = f.getAll('events');
            if (!event_types.length) {
              setMessage('请选择跟踪事件');
              return;
            }
            setBusy(true);
            try {
              await api.writeResearch('reports/' + encodeURIComponent(r.id) + '/watch', {
                level: Number(f.get('level')),
                authorized: true,
                event_types,
                interval_seconds: Number(f.get('hours')) * 3600,
                watch_items: [metric],
                questions: r.questions.length ? r.questions.map((q) => q.question) : ['公告披露'],
                counter_conditions: f.get('counter') ? [f.get('counter')] : [],
                hypotheses: hypothesis
                  ? [
                      {
                        hypothesis,
                        metric,
                        unit: units[metric],
                        support_gte: f.get('support') ? Number(f.get('support')) : null,
                        counter_lte: f.get('against') ? Number(f.get('against')) : null,
                      },
                    ]
                  : [],
                budget: { max_cost_usd: Number(f.get('budget')) },
                notification_prefs: readPrefs(f),
              });
              setSaved(true);
              setShow(false);
              setMessage('已开启跟踪，可在个人中心管理');
            } catch (e) {
              setMessage(feedback(e));
            } finally {
              setBusy(false);
            }
          }}
        >
          <p>
            {r.symbol} · 原报告 {r.id} · 截止 {local(r.as_of)}。开启前的变化可通过追加调查补查。
          </p>
          <label>
            原假设
            <input
              name="view"
              defaultValue={
                r.hypothesis_updates?.[0]?.hypothesis ?? r.hypotheses?.[0] ?? r.questions[0]?.question
              }
            />
          </label>
          <label>
            观察指标
            <select value={metric} onChange={(e) => setMetric(e.target.value)}>
              <option value="close">收盘价（元）</option>
              <option value="pct_chg">涨跌幅（%）</option>
              <option value="volume_ratio">量比（倍）</option>
              <option value="operating_cashflow">经营现金流（千元）</option>
            </select>
          </label>
          <label>
            支持条件 ≥<input name="support" type="number" step="any" />
          </label>
          <label>
            反证条件 ≤<input name="against" type="number" step="any" />
          </label>
          <label>
            待核实事项
            <input name="counter" defaultValue={r.open_questions?.[0]} />
          </label>
          <label>
            自主等级
            <select name="level" defaultValue="3">
              <option value="1">L1 仅关联</option>
              <option value="2">L2 仅整理</option>
              <option value="3">L3 范围内增量研究</option>
              <option value="4">L4 显式授权研究</option>
            </select>
          </label>
          {Object.entries({ announcement: '公告披露', price_anomaly: '收盘异动', schedule: '到期检查' }).map(
            ([k, v]) => (
              <label key={k}>
                <input type="checkbox" name="events" value={k} defaultChecked />
                {v}
              </label>
            ),
          )}
          <label>
            到期间隔（小时）
            <input name="hours" type="number" required min="1" defaultValue="24" />
          </label>
          <label>
            每次预算（美元）
            <input name="budget" type="number" required min="0" max="1" step=".01" defaultValue="1" />
          </label>
          <NotificationFields />
          <p>
            仅使用行情、财务、公告和新闻。收盘涨跌幅绝对值达到 3% 或量比达到 1.8
            时检查，所有时间均为北京时间。
          </p>
          <button className="cp-primary" disabled={busy}>
            确认开启跟踪
          </button>
        </form>
      )}
      <span role="status">{message}</span>
    </div>
  );
}

function MemoryRow({
  m,
  api,
  write,
  fail,
}: {
  m: Memory;
  api: CopilotApi;
  write: Write;
  fail: (s: string) => void;
}) {
  const [text, setText] = useState(m.content),
    [preview, setPreview] = useState<Preview>();
  const path = 'memory/' + m.id;
  const version = { expected_version: m.version };
  return (
    <article className="cp-paper">
      <h3>
        {{ profile: '用户画像', core: '长期记忆', daily: '日常经历' }[m.kind]} ·{' '}
        {m.status === 'candidate' ? '待确认' : '已确认'} · v{m.version}
      </h3>
      <textarea aria-label="记忆内容" value={text} onChange={(e) => setText(e.target.value)} />
      <div className="cp-actions">
        <button onClick={() => write(path, { ...version, content: text }, 'PATCH')}>保存修改</button>
        {m.status === 'candidate' ? (
          <>
            {m.kind === 'profile' && !preview ? (
              <button
                onClick={() =>
                  api
                    .personal<Preview>(path + '/merge-preview')
                    .then((p) => {
                      setPreview(p);
                      setText(p.content);
                    })
                    .catch((e) => fail(feedback(e)))
                }
              >
                合并预览
              </button>
            ) : (
              <button
                onClick={() =>
                  write(path + '/confirm', {
                    expected_version: preview?.expected_version ?? m.version,
                    expected_base_version: preview?.base_version ?? m.base_version,
                    final_content: text,
                  })
                }
              >
                确认候选
              </button>
            )}
            <button onClick={() => write(path + '/reject', version)}>拒绝</button>
          </>
        ) : (
          <button onClick={() => write(path + '/forget', version)}>遗忘</button>
        )}
      </div>
    </article>
  );
}
type Write = (path: string, body: object, method?: string) => Promise<boolean>;

export function Personal({
  api,
  open,
  tab,
  navigate,
  count,
}: Props & { tab: Hub; navigate: (tab: Hub) => void; count: (n: number) => void }) {
  const [notice, setNotice] = useState('');
  const [error, fail] = useState(''),
    [revision, reload] = useState(0),
    [busy, setBusy] = useState(false);
  const [kind, setKind] = useState('profile'),
    [query, setQuery] = useState(''),
    [draft, setDraft] = useState('');
  const [memory, setMemory] = useState<Memory[]>([]),
    [goals, setGoals] = useState<Goal[]>([]),
    [tasks, setTasks] = useState<Task[]>([]);
  const [reports, setReports] = useState<Artifact[]>([]),
    [notices, setNotices] = useState<Notice[]>([]),
    [detail, setDetail] = useState<unknown>();
  useEffect(() => {
    let live = true;
    const load = async () => {
      if (tab === 'memory') {
        const r = await api.personal<List<Memory>>(
          'memory?' + new URLSearchParams({ kind, q: query, limit: '50' }),
        );
        if (live) setMemory(r.items);
      } else if (tab === 'goals') {
        const [g, t] = await Promise.all([
          api.personal<List<Goal>>('goals'),
          api.personal<List<Task>>('tasks'),
        ]);
        if (live) {
          setGoals(g.items);
          setTasks(t.items);
        }
      } else if (tab === 'artifacts') {
        const r = await api.personal<List<Artifact>>('artifacts');
        if (live) setReports(r.items);
      } else {
        const r = await api.personal<List<Notice> & { unread_count: number }>('notifications');
        if (live) {
          setNotices(r.items);
          count(r.unread_count || 0);
        }
      }
    };
    fail('');
    void load().catch((e) => {
      if (live) fail(feedback(e));
    });
    return () => {
      live = false;
    };
  }, [api, kind, query, revision, tab, count]);
  const write: Write = async (path, data, method) => {
    setBusy(true);
    try {
      setNotice('');
      await api.personal(path, data, method);
      setNotice(path.endsWith('pause-goal') ? '已暂停跟踪' : '已保存');
      reload((r) => r + 1);
      if (path === 'memory') setDraft('');
      return true;
    } catch (e) {
      fail(feedback(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  function inspect(path: string) {
    void api
      .personal(path)
      .then(setDetail)
      .catch((e) => fail(feedback(e)));
  }
  return (
    <section className="cp-personal cp-stack">
      <div className="cp-actions">
        {(Object.keys(tabs) as Hub[]).map((k) => (
          <button key={k} aria-pressed={tab === k} onClick={() => navigate(k)}>
            {tabs[k]}
          </button>
        ))}
        <button
          onClick={() => {
            setMemory([]);
            reload((r) => r + 1);
          }}
        >
          刷新
        </button>
      </div>
      {error ? <p role="alert">{error}</p> : notice && <p role="status">{notice}</p>}
      {!error &&
        !busy &&
        {
          memory: memory.length,
          goals: goals.length + tasks.length,
          artifacts: reports.length,
          notifications: notices.length,
        }[tab] === 0 && (
          <p className="cp-meta">
            {
              {
                memory: '暂无匹配记忆',
                goals: '暂无目标或任务',
                artifacts: '暂无可查看的产物',
                notifications: '暂无已送达的提醒',
              }[tab]
            }
          </p>
        )}
      <fieldset disabled={busy} className="cp-stack">
        {tab === 'memory' && (
          <>
            <div className="cp-actions">
              <select aria-label="记忆类型" value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="profile">用户画像</option>
                <option value="core">长期记忆</option>
                <option value="daily">日常经历</option>
              </select>
              <input placeholder="搜索记忆" value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
            <textarea aria-label="新记忆" value={draft} onChange={(e) => setDraft(e.target.value)} />
            <button disabled={!draft.trim()} onClick={() => write('memory', { kind, content: draft })}>
              新建记忆
            </button>
            {memory.map((m) => (
              <MemoryRow key={m.id + ':' + m.version} m={m} api={api} write={write} fail={fail} />
            ))}
          </>
        )}
        {tab === 'goals' && (
          <>
            {goals.map((g) => {
              const patch = (change: object) =>
                write('goals/' + g.id, { expected_version: g.version, ...change }, 'PATCH');
              return (
                <article key={g.id + ':' + g.version} className="cp-paper">
                  <h3>
                    {g.title} · L{g.auth_scope?.level} ·{' '}
                    {(
                      {
                        active: '跟踪中',
                        paused: '已暂停',
                        cancelled: '已取消',
                        completed: '已完成',
                      } as Record<string, string>
                    )[g.status] || g.status}
                  </h3>
                  {g.latest_report_id && (
                    <button onClick={() => open({ report: g.latest_report_id })}>最新报告</button>
                  )}
                  {g.origin_report_id && (
                    <button onClick={() => open({ report: g.origin_report_id })}>原始报告</button>
                  )}
                  <p>
                    {g.sync_error || '最近同步 ' + local(g.last_sync_at)} · 下次检查 {local(g.next_run_at)}
                  </p>
                  {['active', 'paused'].includes(g.status) && (
                    <>
                      <div className="cp-actions">
                        <button
                          onClick={() => patch({ status: g.status === 'active' ? 'paused' : 'active' })}
                        >
                          {g.status === 'active' ? '暂停' : '恢复'}
                        </button>
                        <button onClick={() => patch({ status: 'cancelled' })}>取消跟踪</button>
                      </div>
                      {g.task_payload?.symbol && (
                        <>
                          <details>
                            <summary>通知偏好</summary>
                            <form
                              className="cp-watch"
                              onSubmit={(e) => {
                                e.preventDefault();
                                patch({ notification_prefs: readPrefs(new FormData(e.currentTarget)) });
                              }}
                            >
                              <NotificationFields prefs={g.notification_prefs} />
                              <button>保存通知偏好</button>
                            </form>
                          </details>
                          <details>
                            <summary>编辑跟踪条件</summary>
                            <form
                              className="cp-watch"
                              onSubmit={(e) => {
                                e.preventDefault();
                                const f = new FormData(e.currentTarget);
                                const events = f.getAll('events');
                                if (!events.length) {
                                  fail('请至少保留一个事件');
                                  return;
                                }
                                patch({
                                  auth_scope: {
                                    ...g.auth_scope,
                                    level: Number(f.get('level')),
                                    authorized: true,
                                    allowed_task_types: ['stock_research'],
                                  },
                                  schedule_spec: { interval_seconds: Number(f.get('hours')) * 3600 },
                                  task_payload: {
                                    ...g.task_payload,
                                    event_types: events,
                                    budget: {
                                      ...g.task_payload?.budget,
                                      max_cost_usd: Number(f.get('budget')),
                                    },
                                    anomaly_pct_threshold: Number(f.get('pct')),
                                    volume_ratio_threshold: Number(f.get('ratio')),
                                  },
                                });
                              }}
                            >
                              <label>
                                授权级别
                                <select name="level" defaultValue={g.auth_scope?.level || 3}>
                                  {[1, 2, 3, 4].map((l) => (
                                    <option key={l} value={l}>
                                      L{l} · {l < 3 ? '仅关联' : '允许增量研究'}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              {Object.entries({
                                announcement: '公告披露',
                                price_anomaly: '收盘异动',
                                schedule: '到期检查',
                              }).map(([k, v]) => (
                                <label key={k}>
                                  <input
                                    type="checkbox"
                                    name="events"
                                    value={k}
                                    defaultChecked={g.task_payload?.event_types?.includes(k)}
                                  />
                                  {v}
                                </label>
                              ))}
                              <label>
                                到期间隔（小时）
                                <input
                                  name="hours"
                                  type="number"
                                  required
                                  min="1"
                                  defaultValue={(g.schedule_spec?.interval_seconds ?? 86400) / 3600}
                                />
                              </label>
                              <label>
                                每次预算（美元）
                                <input
                                  name="budget"
                                  type="number"
                                  required
                                  min="0"
                                  max="1"
                                  step=".01"
                                  defaultValue={g.task_payload.budget?.max_cost_usd ?? 1}
                                />
                              </label>
                              <label>
                                涨跌幅阈值（%）
                                <input
                                  type="number"
                                  name="pct"
                                  min=".01"
                                  step="any"
                                  required
                                  defaultValue={g.task_payload.anomaly_pct_threshold}
                                />
                              </label>
                              <label>
                                量比阈值
                                <input
                                  type="number"
                                  name="ratio"
                                  min=".01"
                                  step="any"
                                  required
                                  defaultValue={g.task_payload.volume_ratio_threshold}
                                />
                              </label>
                              <button>确认修改并重新授权</button>
                            </form>
                          </details>
                        </>
                      )}
                    </>
                  )}
                </article>
              );
            })}
            <h2>后台任务</h2>
            {tasks.map((t) => (
              <article className="cp-paper" key={t.id}>
                {t.task_type === 'stock_research' ? '个股研究' : '收盘简报'} · {label(t.status)}{' '}
                <button
                  onClick={() =>
                    t.task_type === 'stock_research' ? open({ task: t.id }) : inspect('tasks/' + t.id)
                  }
                >
                  任务详情
                </button>
              </article>
            ))}
          </>
        )}
        {tab === 'artifacts' &&
          reports.map((r) => (
            <article className="cp-paper" key={r.task_id}>
              <h3>{r.symbol}</h3>
              <p>{r.summary}</p>
              {r.report_id ? (
                <button onClick={() => open({ report: r.report_id })}>展开报告</button>
              ) : (
                <button onClick={() => inspect('tasks/' + r.task_id + '/artifact')}>预览产物</button>
              )}
            </article>
          ))}
        {tab === 'notifications' &&
          notices.map((n) => {
            const path = 'notifications/' + n.id + '/';
            return (
              <article className="cp-paper" key={n.id}>
                <h3>
                  {n.title} · {n.read_at ? '已读' : '未读'}
                </h3>
                <p>{n.summary}</p>
                <Updates items={n.payload_json.hypothesis_updates} />
                {n.payload_json.evidence_refs?.map((x, i) => (
                  <p key={i}>
                    {x.title} · {local(x.published_at)}
                  </p>
                ))}
                <div className="cp-actions">
                  <button
                    onClick={async () => {
                      if (!n.read_at && !(await write(path + 'read', {}))) return;
                      open({ report: n.report_id });
                    }}
                  >
                    展开报告
                  </button>
                  <button onClick={() => open({ report: n.parent_report_id })}>查看旧版报告</button>
                  {!n.read_at && <button onClick={() => write(path + 'read', {})}>标为已读</button>}
                  <button onClick={() => write(path + 'dismiss', {})}>忽略</button>
                  <button onClick={() => write(path + 'pause-goal', {})}>暂停跟踪</button>
                </div>
              </article>
            );
          })}
      </fieldset>
      {detail != null && <pre>{JSON.stringify(detail, null, 2)}</pre>}
    </section>
  );
}
