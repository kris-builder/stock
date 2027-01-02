import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { createIdempotencyKeys } from './api';
import type { CopilotApi } from './copilot-api';
import type {
  Breakdown,
  CacheStatus,
  SymbolListing,
  WatchlistItem,
  WatchlistPatch,
  WatchlistResponse,
} from './copilot-contract';
import {
  Change,
  Citations,
  errorMessage,
  MarketTime,
  percentagePoints,
  RESEARCH_DISCLAIMER,
  sourceLabel,
  useCopilotLoad,
} from './copilot-ui';
import { formatCurrency, formatPrice, formatRatio } from './format';
import { Table } from './ui';

const LazyChart = lazy(() => import('./charts').then((m) => ({ default: m.Chart })));

const cacheLabels: Record<CacheStatus, string> = {
  fresh: '行情已更新', stale: '行情待更新', syncing: '行情更新中', empty: '暂无行情',
};
const assetLabels = { stock: 'A 股', etf: 'ETF' };

export function FinancialBreakdown({ data }: { data: Breakdown }) {
  return <div className="cp-breakdown">
    <p>{data.summary}</p>
    {data.status === 'NO_EVIDENCE' && <p className="cp-empty" role="status">暂无足够的公开财报证据。</p>}
    <div className="cp-breakdown-notes">
      <section><h3>超预期与亮点</h3>
        {data.beats.length ? <ul className="cp-facts">{data.beats.map((item, i) => <li key={i}>{item}</li>)}</ul>
          : <p className="cp-meta">暂无有依据的亮点。</p>}
      </section>
      <section><h3>风险雷区</h3>
        {data.risks.length ? <ul className="cp-facts">{data.risks.map((item, i) => <li key={i}>{item}</li>)}</ul>
          : <p className="cp-meta">暂无可核对的风险提示。</p>}
      </section>
    </div>
    <h3>核心指标</h3>
    <Table headers={['报告期', '报告类型', '营业收入', '营收同比', '净利润', '净利同比', 'ROE', '毛利率', '经营现金流', '市盈率（TTM）', '市净率']}
      empty="暂无可用的财务指标。" rows={data.metrics.map((metric, i) => ({
        id: i,
        cells: [
          <MarketTime value={metric.report_period} />, metric.report_type,
          formatCurrency(metric.revenue), percentagePoints(metric.revenue_yoy_pct, true),
          formatCurrency(metric.net_profit), percentagePoints(metric.net_profit_yoy_pct, true),
          percentagePoints(metric.roe_pct), percentagePoints(metric.gross_margin_pct),
          formatCurrency(metric.operating_cashflow), formatRatio(metric.pe_ttm), formatRatio(metric.pb),
        ],
      }))} />
    <Citations items={data.citations} />
    <p className="cp-disclaimer">{data.disclaimer || RESEARCH_DISCLAIMER}</p>
  </div>;
}

type Shortcut = Pick<SymbolListing, 'symbol' | 'name' | 'asset_type'>;
type OpenStock = (item: Shortcut) => void;
function ResearchButton({ item, open }: { item: Shortcut; open: OpenStock }) {
  return item.asset_type === 'stock'
    ? <button className="cp-button" onClick={() => open(item)}>深度研究</button>
    : <button className="cp-button" disabled>首版仅支持 A 股个股研究</button>;
}

function WatchAlertBar({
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
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSavedNotice('');
    try {
      await onSave(item.symbol, {
        watch_focus: focus.trim(),
        alert_enabled: enabled,
        quiet_start: quietStart,
        quiet_end: quietEnd,
        daily_limit: Number(dailyLimit),
      });
      setSavedNotice('提醒设置已保存');
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="cp-personal cp-stack" aria-label="关注与轻提醒设置" onSubmit={(e) => void submit(e)}>
      <div className="cp-watch">
        <label>
          关注要点
          <input
            aria-label="关注要点"
            value={focus}
            maxLength={500}
            placeholder="一句话写下关注要点，例如：毛利率、订单、现金流"
            onChange={(e) => setFocus(e.target.value)}
          />
        </label>
        <label>
          <input
            type="checkbox"
            aria-label="开启异动/公告提醒"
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
        </div>
      </details>
      <div className="cp-actions">
        <button className="cp-button cp-primary" disabled={saving}>
          {saving ? '保存中…' : '保存关注设置'}
        </button>
        {savedNotice && <span className="cp-meta" role="status">{savedNotice}</span>}
      </div>
    </form>
  );
}

function SymbolDetail({
  api,
  item,
  shortcut,
  onSaveWatch,
}: {
  api: CopilotApi;
  item: WatchlistItem;
  shortcut: React.ReactNode;
  onSaveWatch: (symbol: string, patch: WatchlistPatch) => Promise<void>;
}) {
  const { symbol, name } = item;
  const [showReport, setShowReport] = useState(false);
  const [barRetry, setBarRetry] = useState(0);
  const [reportRetry, setReportRetry] = useState(0);
  const loadBars = useCallback((signal: AbortSignal) => api.bars(symbol, signal), [api, symbol, barRetry]);
  const loadReport = useCallback((signal: AbortSignal) => api.breakdown(symbol, signal), [api, symbol, reportRetry]);
  const market = useCopilotLoad(loadBars);
  const report = useCopilotLoad(showReport ? loadReport : null);

  return <section className="cp-paper cp-detail cp-stack" aria-label={name + '详情'}>
    <header className="cp-section-head">
      <div><h2>{name} <span className="cp-meta">{symbol}</span></h2><p className="cp-meta">前复权日 K · 近 120 日</p></div>
      {shortcut}
      <button className="cp-button" aria-expanded={showReport} aria-controls="financial-breakdown"
        onClick={() => setShowReport((visible) => !visible)}>{showReport ? '收起财报拆解' : '财报白话拆解'}</button>
    </header>
    {!market ? <p className="cp-empty" role="status">正在读取日 K 线…</p>
      : market.error ? <div className="cp-empty">
        <p className="cp-error" role="alert">日 K 线暂不可用。{market.error}</p>
        <button className="cp-button" onClick={() => setBarRetry((n) => n + 1)}>重试行情</button>
      </div> : market.data && <>
        {market.data.bars.length > 0 ? <div className="cp-chart">
          <Suspense fallback={<p className="cp-meta" role="status">正在加载图表组件…</p>}>
            <LazyChart data={{ kind: 'candles', bars: market.data.bars }} label={name + '日 K 线'} />
          </Suspense>
        </div> : <p className="cp-empty">暂无日线行情。</p>}
        {market.data.as_of && <p className="cp-meta">行情截至 <MarketTime value={market.data.as_of} /> · {sourceLabel(market.data.source)}</p>}
      </>}
    <WatchAlertBar key={item.symbol + ':' + String(item.alert_enabled)} item={item} onSave={onSaveWatch} />
    <section id="financial-breakdown" className="cp-report" hidden={!showReport} aria-label="财报拆解">
      {showReport && <>
        <h2>财报拆解</h2>
        {!report ? <p className="cp-empty" role="status">正在读取财报与公告…</p>
          : report.error ? <div className="cp-empty">
            <p className="cp-error" role="alert">财报拆解暂不可用。{report.error}</p>
            <button className="cp-button" onClick={() => setReportRetry((n) => n + 1)}>重试财报</button>
          </div> : report.data && <FinancialBreakdown data={report.data} />}
      </>}
    </section>
  </section>;
}

export function WatchlistPage({ api, onChanged, openStock }: { openStock: OpenStock; api: CopilotApi; onChanged: () => void }) {
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const [list, setList] = useState<WatchlistResponse>();
  const [listError, setListError] = useState('');
  const [loadingList, setLoadingList] = useState(true);
  const [revision, setRevision] = useState(0);
  const [mutationError, setMutationError] = useState('');
  const [changing, setChanging] = useState(false);
  const mutating = useRef(false);
  const [keys, setKeys] = useState(createIdempotencyKeys);

  const term = query.trim();
  const search = useCallback((signal: AbortSignal) => api.search(term, signal), [api, term]);
  const results = useCopilotLoad(term ? search : null, 180);
  const items = list?.items ?? [];
  const current = items.find((item) => item.symbol === selected);

  useEffect(() => {
    const controller = new AbortController();
    api.watchlist(controller.signal).then((data) => {
      if (controller.signal.aborted) return;
      setList(data);
      setKeys(createIdempotencyKeys());
      setListError('');
      setLoadingList(false);
    }, (error: unknown) => {
      if (controller.signal.aborted) return;
      setListError(errorMessage(error));
      setLoadingList(false);
    });
    return () => controller.abort();
  }, [api, revision]);

  function refresh() {
    setLoadingList(true);
    setListError('');
    setRevision((n) => n + 1);
  }

  async function mutate(task: () => Promise<void>) {
    if (mutating.current || loadingList) return;
    mutating.current = true;
    setChanging(true);
    setMutationError('');
    try {
      await task();
      onChanged();
    } catch (error) {
      setMutationError(errorMessage(error));
    } finally {
      mutating.current = false;
      setChanging(false);
    }
  }

  function add(item: SymbolListing) {
    const body = { symbol: item.symbol, name: item.name, asset_type: item.asset_type, group_name: '默认自选' };
    void mutate(async () => {
      const identity = { symbol: item.symbol };
      const saved = await api.add(body, keys.for('add', identity));
      keys.complete('add', identity);
      keys.complete('remove', identity);
      setList((previous) => ({
        as_of: previous?.as_of ?? saved.created_at,
        items: [...(previous?.items ?? []).filter((entry) => entry.symbol !== saved.symbol), saved],
      }));
    });
  }

  function remove(symbol: string) {
    const body = { symbol };
    void mutate(async () => {
      const result = await api.remove(symbol, keys.for('remove', body));
      if (!result.deleted) throw new Error('移除未完成，请刷新自选后重试。');
      keys.complete('remove', body);
      keys.complete('add', body);
      setList((previous) => previous && { ...previous, items: previous.items.filter((item) => item.symbol !== result.symbol) });
      setSelected((previous) => previous === result.symbol ? null : previous);
    });
  }

  async function saveWatch(symbol: string, patch: WatchlistPatch) {
    await mutate(async () => {
      const updated = await api.patchWatch(symbol, patch);
      setList((previous) =>
        previous && {
          ...previous,
          items: previous.items.map((item) => (item.symbol === updated.symbol ? updated : item)),
        },
      );
    });
  }

  return <div className="cp-stack">
    <section className="cp-paper cp-search" aria-labelledby="symbol-query">
      <label htmlFor="symbol-query">搜索 A 股或 ETF</label>
      <input id="symbol-query" type="search" value={query} maxLength={120} autoComplete="off"
        placeholder="输入代码、名称或拼音简称" onChange={(event) => setQuery(event.target.value)} />
      {term && (!results ? <p className="cp-meta" role="status">正在搜索…</p>
        : results.error ? <p className="cp-error" role="alert">搜索失败。{results.error}</p>
          : results.data && (results.data.items.length ? <ul className="cp-search-results" aria-label="搜索结果">
            {results.data.items.map((item) => {
              const added = items.some((entry) => entry.symbol === item.symbol);
              return <li key={item.symbol}>
                <div><strong>{item.name}</strong><p className="cp-meta">
                  {item.symbol} · {assetLabels[item.asset_type]}{item.industry && ' · ' + item.industry}
                </p></div>
                <button className="cp-button" aria-label={added ? item.name + '已自选' : '添加' + item.name}
                  disabled={added || changing || loadingList || !list} onClick={() => add(item)}>
                  {added ? '已自选' : '加入自选'}
                </button>
              </li>;
            })}
          </ul> : <p className="cp-empty">没有找到匹配的标的。</p>))}
    </section>
    <section className="cp-paper cp-watchlist" aria-labelledby="watchlist-title">
      <header className="cp-section-head">
        <div><h2 id="watchlist-title">自选列表</h2>
          {list && <p className="cp-meta">{items.length} 只标的 · <MarketTime value={list.as_of} /></p>}</div>
        <button className="cp-button" disabled={loadingList || changing} onClick={refresh}>刷新行情</button>
      </header>
      {loadingList && <p className="cp-meta" role="status">正在读取自选行情…</p>}
      {listError && <p className="cp-error" role="alert">自选列表暂不可用。{listError}</p>}
      {mutationError && <p className="cp-error" role="alert">自选更新失败。{mutationError}</p>}
      {list && <Table headers={['标的', '最新收盘', '涨跌幅', '异动', '行情状态', '操作']}
        empty="还没有自选。从上方搜索并添加关注的标的。"
        rows={items.map((item) => ({
          id: item.id,
          cells: [
            <button className="cp-symbol" aria-pressed={selected === item.symbol} onClick={() => setSelected(item.symbol)}>
              <strong>{item.name}</strong><span className="cp-meta">{item.symbol} · {assetLabels[item.asset_type]}</span>
            </button>,
            formatPrice(item.latest_close), <Change value={item.pct_chg} />,
            <div className="cp-actions">
              {item.is_anomaly ? <span className="cp-badge cp-anomaly">盘后异动</span> : '—'}
              {item.alert_enabled && <span className="cp-badge">提醒已开</span>}
            </div>,
            <div><span className="cp-badge" data-cache={item.cache_status}>{cacheLabels[item.cache_status]}</span>
              {item.trade_date && <p className="cp-meta"><MarketTime value={item.trade_date} /></p>}</div>,
            <div className="cp-actions"><ResearchButton item={item} open={openStock} />
            <button className="cp-button" aria-label={'移除' + item.name} disabled={changing || loadingList}
              onClick={() => remove(item.symbol)}>移除</button></div>,
          ],
        }))} />}
    </section>
    {current && (
      <SymbolDetail
        key={current.symbol}
        api={api}
        item={current}
        onSaveWatch={saveWatch}
        shortcut={<ResearchButton item={current} open={openStock} />}
      />
    )}
  </div>;
}
export default WatchlistPage;
