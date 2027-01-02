import { useEffect, useState } from 'react';
import { ApiError } from './api';
import type { CopilotApi } from './copilot-api';
import type { WatchlistItem, WatchlistPatch } from './copilot-contract';
import { personalTabs, type Hub, type Target } from './copilot-research-common';
import { external, shanghai, type Report } from './copilot-research-model';

export const tabs = personalTabs;
export type { Hub };

type Props = { api: CopilotApi; open: (target: Target) => void; watch?: (ids: string[]) => void };

export type MemoryKind = 'profile' | 'core' | 'episode';
const memoryKinds: { key: MemoryKind; label: string; hint: string }[] = [
  { key: 'profile', label: '个人画像', hint: '长期稳定的投资风格、持仓习惯与关注偏好' },
  { key: 'core', label: '核心偏好', hint: '常看指标、研究纪律与重点跟踪线索' },
  { key: 'episode', label: '历史经历', hint: '按日期沉淀的复盘事件与对话记忆' },
];
const kindLabels: Record<MemoryKind, string> = {
  profile: '个人画像',
  core: '核心偏好',
  episode: '历史经历',
};

type Memory = {
  id: string;
  kind: MemoryKind;
  title?: string;
  category?: string;
  content: string;
  version: number;
  valid_at: string;
  invalid_at: string | null;
  day_date?: string | null;
  can_undo?: boolean;
  updated_at?: string;
};

type LightNotification = {
  id: string;
  symbol: string;
  event_type?: string;
  title: string;
  summary: string;
  source_url?: string;
  source_title?: string;
  report_id?: string | null;
  read_at?: string | null;
  delivered_at?: string | null;
  created_at?: string | null;
  payload_json?: { task_id?: string; watch_focus?: string };
};

type DeepResearchResult = {
  notification_id: string;
  symbol: string;
  task_id?: string | null;
  report_id?: string | null;
  status: string;
};

type Artifact = { task_id: string; report_id?: string | null; summary: string; symbol?: string | null; created_at?: string };
type List<T> = { items: T[] };

const feedback = (e: unknown) =>
  e instanceof ApiError && e.status === 409
    ? '内容已变更，请刷新后核对再提交'
    : e instanceof Error
      ? e.message
      : '请求失败，请重试';

export function WatchPanel({ api, report: r }: { api: CopilotApi; report: Report }) {
  const [show, setShow] = useState(false);
  const [focus, setFocus] = useState(r.open_questions?.[0] || r.questions?.[0]?.question || '');
  const [enabled, setEnabled] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMessage('');
    try {
      await api.writeResearch('reports/' + encodeURIComponent(r.id) + '/watch', {
        watch_focus: focus.trim(),
        alert_enabled: enabled,
      });
      setShow(false);
      setMessage(enabled ? '已开启该标的轻提醒，可在个人中心或自选页调整。' : '已更新关注设置。');
    } catch (err) {
      setMessage(feedback(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="cp-personal">
      <button type="button" aria-expanded={show} onClick={() => setShow((v) => !v)}>
        {show ? '收起关注提醒' : '关注与轻提醒'}
      </button>
      {show && (
        <form className="cp-watch" onSubmit={(e) => void save(e)}>
          <label>
            关注要点
            <input
              aria-label="关注要点"
              value={focus}
              maxLength={500}
              placeholder="例如：跟踪毛利率变化、大额订单与现金流公告"
              onChange={(e) => setFocus(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            开启异动/公告提醒
          </label>
          <button className="cp-primary" disabled={busy}>
            {busy ? '保存中…' : '保存关注提醒'}
          </button>
        </form>
      )}
      {message && <p role="status" className="cp-meta">{message}</p>}
    </div>
  );
}

type Write = (path: string, body?: object, method?: string, successText?: string) => Promise<boolean>;

function MemoryRow({ m, write }: { m: Memory; write: Write }) {
  const [title, setTitle] = useState(m.title ?? '');
  const [text, setText] = useState(m.content);
  const path = 'memory/' + encodeURIComponent(m.id);

  if (m.invalid_at) {
    return (
      <article className="cp-paper cp-stack">
        <h3>{kindLabels[m.kind]} · v{m.version} {m.title}</h3>
        <span className="cp-meta">生效于 {shanghai(m.valid_at)}</span>
        <span className="cp-meta" style={{ color: 'gray' }}>已失效于 {shanghai(m.invalid_at)}</span>
        <p>{m.content}</p>
      </article>
    );
  }

  return (
    <article className="cp-paper cp-stack">
      <div className="cp-section-head">
        <h3>
          {kindLabels[m.kind] ?? m.kind}
          {m.day_date ? ` · ${m.day_date}` : ''} · v{m.version}
        </h3>
        <span className="cp-meta">生效于 {shanghai(m.valid_at)}</span>
      </div>
      <input
        aria-label="记忆标题"
        value={title}
        maxLength={120}
        placeholder="可选标题"
        onChange={(e) => setTitle(e.target.value)}
      />
      <textarea
        aria-label="记忆内容"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="cp-actions">
        <button
          disabled={!text.trim()}
          onClick={() =>
            void write(
              path,
              { expected_version: m.version, content: text.trim(), title: title.trim() },
              'PATCH',
              '已保存记忆修改',
            )
          }
        >
          保存修改
        </button>
        {m.can_undo && (
          <button onClick={() => void write(path + '/undo', {}, 'POST', '已撤销上一步修改')}>
            撤销
          </button>
        )}
        <button onClick={() => void write(path, undefined, 'DELETE', '已删除记忆')}>
          删除
        </button>
      </div>
    </article>
  );
}

function WatchSettingRow({
  item,
  onSave,
}: {
  item: WatchlistItem;
  onSave: (symbol: string, patch: WatchlistPatch) => Promise<void>;
}) {
  const [focus, setFocus] = useState(item.watch_focus ?? '');
  const [enabled, setEnabled] = useState(Boolean(item.alert_enabled));
  const [quietStart, setQuietStart] = useState(item.quiet_start ?? '22:00');
  const [quietEnd, setQuietEnd] = useState(item.quiet_end ?? '08:00');
  const [dailyLimit, setDailyLimit] = useState(item.daily_limit ?? 3);
  const [pctThreshold, setPctThreshold] = useState(item.anomaly_pct_threshold ?? 3);
  const [volThreshold, setVolThreshold] = useState(item.volume_ratio_threshold ?? 1.8);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setFocus(item.watch_focus ?? '');
    setEnabled(Boolean(item.alert_enabled));
    setQuietStart(item.quiet_start ?? '22:00');
    setQuietEnd(item.quiet_end ?? '08:00');
    setDailyLimit(item.daily_limit ?? 3);
    setPctThreshold(item.anomaly_pct_threshold ?? 3);
    setVolThreshold(item.volume_ratio_threshold ?? 1.8);
  }, [
    item.watch_focus,
    item.alert_enabled,
    item.quiet_start,
    item.quiet_end,
    item.daily_limit,
    item.anomaly_pct_threshold,
    item.volume_ratio_threshold,
  ]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      await onSave(item.symbol, {
        watch_focus: focus.trim(),
        alert_enabled: enabled,
        quiet_start: quietStart,
        quiet_end: quietEnd,
        daily_limit: Number(dailyLimit),
        anomaly_pct_threshold: Number(pctThreshold),
        volume_ratio_threshold: Number(volThreshold),
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <article className="cp-paper">
      <form className="cp-stack" onSubmit={(e) => void submit(e)}>
        <div className="cp-section-head">
          <h3>
            {item.name} <span className="cp-meta">{item.symbol}</span>
          </h3>
          <span className="cp-badge">{enabled ? '提醒已开启' : '提醒已关闭'}</span>
        </div>
        <div className="cp-watch">
          <label>
            关注要点
            <input
              aria-label={`${item.name}关注要点`}
              value={focus}
              maxLength={500}
              placeholder="一句话写下最关心的变化，例如：毛利率、订单、现金流"
              onChange={(e) => setFocus(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              aria-label={`${item.name}开启异动/公告提醒`}
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            开启异动/公告提醒
          </label>
        </div>
        <details>
          <summary>默认设置（静默时段与日上限）</summary>
          <div className="cp-watch">
            <label>
              静默开始
              <input type="time" value={quietStart} onChange={(e) => setQuietStart(e.target.value)} />
            </label>
            <label>
              静默结束
              <input type="time" value={quietEnd} onChange={(e) => setQuietEnd(e.target.value)} />
            </label>
            <label>
              单日上限
              <input
                type="number"
                min={0}
                max={50}
                value={dailyLimit}
                onChange={(e) => setDailyLimit(Number(e.target.value))}
              />
            </label>
            <label>
              异动涨跌幅阈值（%）
              <input
                type="number"
                min={0.1}
                max={100}
                step={0.1}
                value={pctThreshold}
                onChange={(e) => setPctThreshold(Number(e.target.value))}
              />
            </label>
            <label>
              量比阈值
              <input
                type="number"
                min={0.1}
                max={100}
                step={0.1}
                value={volThreshold}
                onChange={(e) => setVolThreshold(Number(e.target.value))}
              />
            </label>
          </div>
        </details>
        <div className="cp-actions">
          <button className="cp-primary" disabled={saving}>
            {saving ? '保存中…' : '保存设置'}
          </button>
        </div>
      </form>
    </article>
  );
}

export function Personal({
  api,
  open,
  watch,
  tab,
  navigate,
  count,
}: Props & { tab: Hub; navigate: (tab: Hub) => void; count: (n: number) => void }) {
  const [notice, setNotice] = useState('');
  const [error, fail] = useState('');
  const [revision, reload] = useState(0);
  const [busy, setBusy] = useState(false);

  const [includeHistorical, setIncludeHistorical] = useState(false);
  const [filterKind, setFilterKind] = useState<'all' | MemoryKind>('all');
  const [createKind, setCreateKind] = useState<MemoryKind>('core');
  const [query, setQuery] = useState('');
  const [draftTitle, setDraftTitle] = useState('');
  const [draft, setDraft] = useState('');

  const [memory, setMemory] = useState<Memory[]>([]);
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [reports, setReports] = useState<Artifact[]>([]);
  const [notices, setNotices] = useState<LightNotification[]>([]);

  useEffect(() => {
    let live = true;
    const load = async () => {
      if (tab === 'memory') {
        const params = new URLSearchParams();
        if (includeHistorical) params.set('include_historical', 'true');
        else params.set('limit', '50');
        if (filterKind !== 'all') params.set('kind', filterKind);
        if (query.trim()) params.set('q', query.trim());
        const r = await api.personal<List<Memory>>('memory?' + params);
        if (live) setMemory(r.items ?? []);
      } else if (tab === 'watches') {
        const r = await api.watchlist();
        if (live) setWatchlist(r.items ?? []);
      } else if (tab === 'artifacts') {
        const r = await api.personal<List<Artifact>>('artifacts');
        if (live) setReports(r.items ?? []);
      } else {
        const r = await api.personal<List<LightNotification> & { unread_count: number }>('notifications');
        if (live) {
          setNotices(r.items ?? []);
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
  }, [api, filterKind, includeHistorical, query, revision, tab, count]);

  const write: Write = async (path, data, method, successText = '已保存') => {
    setBusy(true);
    try {
      setNotice('');
      fail('');
      await api.personal(path, data, method);
      setNotice(successText);
      reload((r) => r + 1);
      if (path === 'memory' && method !== 'DELETE') {
        setDraft('');
        setDraftTitle('');
      }
      return true;
    } catch (e) {
      fail(feedback(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  async function saveWatch(symbol: string, patch: WatchlistPatch) {
    setBusy(true);
    setNotice('');
    fail('');
    try {
      const updated = await api.patchWatch(symbol, patch);
      setWatchlist((prev) => prev.map((item) => (item.symbol === updated.symbol ? updated : item)));
      setNotice(`已更新 ${updated.name} 关注与提醒设置`);
    } catch (e) {
      fail(feedback(e));
    } finally {
      setBusy(false);
    }
  }

  async function triggerDeepResearch(item: LightNotification) {
    setBusy(true);
    setNotice('');
    fail('');
    try {
      const res = await api.personal<DeepResearchResult>(
        'notifications/' + encodeURIComponent(item.id) + '/deep-research',
        {},
        'POST',
      );
      if (res.report_id) {
        open({ report: res.report_id });
      } else if (res.task_id) {
        watch?.([res.task_id]);
        open({ task: res.task_id });
      } else {
        reload((r) => r + 1);
      }
    } catch (e) {
      fail(feedback(e));
    } finally {
      setBusy(false);
    }
  }

  const groupedMemories = includeHistorical
    ? [{ key: 'timeline', label: '观点演变', hint: '按生效时间排列', items: memory }]
    : memoryKinds
        .filter((g) => filterKind === 'all' || filterKind === g.key)
        .map((g) => ({
          ...g,
          items: memory.filter((m) => m.kind === g.key),
        }));

  return (
    <section className="cp-personal cp-stack">
      <div className="cp-actions">
        {(Object.keys(tabs) as Hub[]).map((k) => (
          <button key={k} aria-pressed={tab === k} onClick={() => navigate(k)}>
            {tabs[k]}
          </button>
        ))}
        <button onClick={() => reload((r) => r + 1)}>刷新</button>
      </div>
      {error ? <p role="alert">{error}</p> : notice && <p role="status">{notice}</p>}

      <fieldset disabled={busy} className="cp-stack">
        {tab === 'memory' && (
          <>
            <label>
              <input
                type="checkbox"
                checked={includeHistorical}
                onChange={(e) => {
                  setMemory([]);
                  setIncludeHistorical(e.target.checked);
                }}
              />
              显示历史已失效观点
            </label>
            <article className="cp-paper cp-stack">
              <h2>随手记一条备忘</h2>
              <div className="cp-actions">
                <select
                  aria-label="新建记忆分组"
                  value={createKind}
                  onChange={(e) => setCreateKind(e.target.value as MemoryKind)}
                >
                  {memoryKinds.map((g) => (
                    <option key={g.key} value={g.key}>
                      {g.label}
                    </option>
                  ))}
                </select>
                <input
                  aria-label="新记忆标题"
                  placeholder="可选标题"
                  value={draftTitle}
                  maxLength={120}
                  onChange={(e) => setDraftTitle(e.target.value)}
                />
              </div>
              <textarea
                aria-label="新记忆"
                placeholder="记录你的投资偏好、关注逻辑或复盘心得…"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
              />
              <div>
                <button
                  className="cp-primary"
                  disabled={!draft.trim()}
                  onClick={() =>
                    void write(
                      'memory',
                      { kind: createKind, content: draft.trim(), title: draftTitle.trim() },
                      'POST',
                      '已记录新记忆',
                    )
                  }
                >
                  保存备忘
                </button>
              </div>
            </article>

            <div className="cp-actions">
              <select
                aria-label="筛选记忆分组"
                value={filterKind}
                onChange={(e) => setFilterKind(e.target.value as 'all' | MemoryKind)}
              >
                <option value="all">全部分组（2+1 备忘录）</option>
                {memoryKinds.map((g) => (
                  <option key={g.key} value={g.key}>
                    {g.label}
                  </option>
                ))}
              </select>
              <input
                aria-label="搜索记忆"
                placeholder="搜索记忆关键词"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>

            {groupedMemories.map((group) => (
              <section key={group.key} className="cp-stack" aria-label={group.label}>
                <div className="cp-section-head">
                  <h2>{group.label}</h2>
                  <span className="cp-meta">{group.hint}</span>
                </div>
                {group.items.length > 0 ? (
                  group.items.map((m) => (
                    <MemoryRow key={m.id + ':' + m.version} m={m} write={write} />
                  ))
                ) : (
                  <p className="cp-meta">暂无{group.label}记录</p>
                )}
              </section>
            ))}
          </>
        )}

        {tab === 'watches' && (
          <>
            {watchlist.length === 0 ? (
              <p className="cp-meta">暂无自选标的，请先在“我的自选与持仓”中添加关注标的。</p>
            ) : (
              watchlist.map((item) => (
                <WatchSettingRow key={item.symbol} item={item} onSave={saveWatch} />
              ))
            )}
          </>
        )}

        {tab === 'notifications' && (
          <>
            {notices.length === 0 ? (
              <p className="cp-meta">暂无已送达的轻提醒。</p>
            ) : (
              notices.map((n) => {
                const path = 'notifications/' + encodeURIComponent(n.id) + '/';
                const href = external(n.source_url);
                return (
                  <article className="cp-paper cp-stack" key={n.id}>
                    <div className="cp-section-head">
                      <h3>
                        {n.title}{' '}
                        <span className="cp-badge">{n.read_at ? '已读' : '未读'}</span>
                      </h3>
                      <span className="cp-meta">
                        {n.symbol} · {shanghai(n.delivered_at || n.created_at || undefined)}
                      </span>
                    </div>
                    <p>{n.summary}</p>
                    {href ? (
                      <p className="cp-meta">
                        来源：
                        <a href={href} target="_blank" rel="noopener noreferrer">
                          {n.source_title || '查看原始来源'} ↗
                        </a>
                      </p>
                    ) : n.source_title ? (
                      <p className="cp-meta">来源：{n.source_title}</p>
                    ) : null}
                    <div className="cp-actions">
                      <button
                        className="cp-primary"
                        onClick={() => void triggerDeepResearch(n)}
                      >
                        一键展开深研
                      </button>
                      {n.report_id && (
                        <button onClick={() => open({ report: n.report_id! })}>查看研报</button>
                      )}
                      {!n.read_at && (
                        <button onClick={() => void write(path + 'read', {}, 'POST', '已标为已读')}>
                          标为已读
                        </button>
                      )}
                      <button onClick={() => void write(path + 'dismiss', {}, 'POST', '已忽略该提醒')}>
                        忽略
                      </button>
                    </div>
                  </article>
                );
              })
            )}
          </>
        )}

        {tab === 'artifacts' && (
          <>
            {reports.length === 0 ? (
              <p className="cp-meta">暂无已生成的研究报告。</p>
            ) : (
              reports
                .filter((r) => Boolean(r.report_id))
                .map((r) => (
                  <article className="cp-paper cp-stack" key={r.report_id || r.task_id}>
                    <div className="cp-section-head">
                      <h3>{r.symbol || '研究报告'}</h3>
                      {r.created_at && <span className="cp-meta">{shanghai(r.created_at)}</span>}
                    </div>
                    <p>{r.summary}</p>
                    <div>
                      <button onClick={() => open({ report: r.report_id! })}>阅读报告</button>
                    </div>
                  </article>
                ))
            )}
          </>
        )}
      </fieldset>
    </section>
  );
}
export default Personal;
