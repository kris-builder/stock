import { useEffect, useState } from 'react';
import type { Api, createIdempotencyKeys } from './api';
import { Chart } from './charts';
import type { AttributionReview, Dashboard, EodResponse, PortfolioItem, StrategyDetail } from './contract';
import { canPromoteReport, Heatmap, TradeTable } from './diagnostics';
import { formatCurrency, formatDrawdown, formatInteger, formatPercent, formatPrice, formatSignedCurrency } from './format';
import { DecimalValue, ErrorNotice, Metric, Panel, RequestId, Table, useTask } from './ui';

export function Promote({ api, keys, strategy, onPromoted }: {
  api: Api; keys: ReturnType<typeof createIdempotencyKeys>; strategy: StrategyDetail;
  onPromoted: (id: string, requestId: string | null) => void;
}) {
  const task = useTask();
  const report = strategy.latest_report;
  const active = strategy.status === 'PAPER_ACTIVE';
  const enabled = canPromoteReport(strategy, report);
  const reasons = report?.gate?.reasons ?? [];
  return <Panel title="晋升模拟盘">
    {!enabled && <div className="notice risk">{active ? '此策略已上架模拟盘。' : <>
      <strong>GATE_NOT_PASSED</strong> · {reasons.length ? '晋升门禁未通过。' : '最新版本需要一份通过门禁的 VERIFIED 报告。'}
      {reasons.length > 0 && <ul>{reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>}
    </>}</div>}
    <form onSubmit={(event) => {
      event.preventDefault();
      if (!enabled || !report) return;
      const body = { version_id: report.version_id, initial_cash: String(new FormData(event.currentTarget).get('initial_cash')) };
      void task.run(async (track) => {
        const scope = 'promote/' + strategy.strategy_id;
        const { data, requestId } = await api.promote(strategy.strategy_id, body, keys.for(scope, body));
        track(requestId);
        onPromoted(data.portfolio_id, requestId);
      });
    }}>
      <fieldset disabled={!enabled || task.busy} className="form-row">
        <label>模拟初始资金<input name="initial_cash" inputMode="decimal" pattern="[0-9]+([.][0-9]+)?" defaultValue="100000.00" required /></label>
        <button type="submit" className="button primary">{task.busy ? '上架中…' : '上架模拟盘'}</button>
      </fieldset>
    </form>
    <ErrorNotice error={task.error} />
    <RequestId id={task.requestId} />
  </Panel>;
}

export function AccountSummary({ dashboard, lastTradeDate }: { dashboard: Dashboard; lastTradeDate?: string | null }) {
  const positions = dashboard.positions.filter((position) => position.total_qty > 0).length;
  const latest = dashboard.nav_curve.reduce((date, point) => point.trade_date > date ? point.trade_date : date, lastTradeDate ?? '');
  return <Panel title="模拟盘账户摘要" className="summary-card">
    <p>最近结算日 {latest || '尚未结算'}。总权益 <DecimalValue raw={dashboard.total_equity} formatted={formatCurrency(dashboard.total_equity)} />
      ，累计收益 <DecimalValue raw={dashboard.total_return} formatted={formatPercent(dashboard.total_return)} />
      ，最大回撤 <DecimalValue raw={dashboard.max_drawdown} formatted={formatDrawdown(dashboard.max_drawdown)} />
      ，当前持有 <DecimalValue raw={positions} formatted={formatInteger(positions)} /> 个标的。</p>
    {dashboard.positions.some(({ frozen_qty }) => frozen_qty > 0) && <p>T+1 冻结份额须等下一交易日方可卖出。</p>}
  </Panel>;
}

export function AttributionReviewCard({ review, onResearch }: { review: AttributionReview; onResearch: (prompt: string) => void }) {
  const groups = [
    { title: '主要贡献', items: review.top_contributors, className: 'market-up' },
    { title: '主要拖累', items: review.top_detractors, className: 'market-down' },
  ];
  return <article className="feature-card">
    <div className="timeline-heading"><strong>{review.headline}</strong><time className="tag">{review.trade_date}</time></div>
    <p>{review.summary}</p>
    {review.overlay_applied && <span className="tag positive">已应用风控叠加</span>}
    <div className="split-grid">
      {groups.map(({ title, items, className }) => <section key={title}>
        <h4 className="muted">{title}</h4>
        {items.length ? <ul>{items.map(({ symbol, pnl }) => <li key={symbol}>{symbol}{' '}
          <DecimalValue raw={pnl} formatted={formatSignedCurrency(pnl)} className={className} /></li>)}</ul>
          : <p className="muted">暂无记录</p>}
      </section>)}
    </div>
    <p className="muted">佣金合计 <DecimalValue raw={review.commission_total} formatted={formatCurrency(review.commission_total)} />
      {' · 滑点合计 '}<DecimalValue raw={review.slippage_total} formatted={formatCurrency(review.slippage_total)} /></p>
    {review.suggested_prompts.length > 0 && <div className="pills prompt-suggestions" role="group" aria-label="复盘研究建议">
      {[...new Set(review.suggested_prompts)].map((prompt) => <button key={prompt} type="button"
        onClick={() => onResearch(prompt)}>{prompt}</button>)}
    </div>}
  </article>;
}

function Account({ api, id, keys, demo, benchmark, lastTradeDate, onSettled, onResearch }: {
  api: Api; id: string; keys: ReturnType<typeof createIdempotencyKeys>; demo: boolean; benchmark?: string;
  lastTradeDate?: string | null;
  onSettled: () => void;
  onResearch: (prompt: string) => void;
}) {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [dashboardRequestId, setDashboardRequestId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [receipt, setReceipt] = useState<EodResponse | null>(null);
  const [reviews, setReviews] = useState<{ items: AttributionReview[]; requestId: string | null } | null>(null);
  const [reviewsError, setReviewsError] = useState<unknown>(null);
  const [reviewsRevision, setReviewsRevision] = useState(0);
  const task = useTask();

  useEffect(() => {
    let current = true;
    api.dashboard(id).then(({ data, requestId }) => {
      if (!current) return;
      setDashboard(data);
      setDashboardRequestId(requestId);
    }, (error: unknown) => { if (current) setLoadError(error); });
    return () => { current = false; };
  }, [api, id]);

  useEffect(() => {
    let current = true;
    setReviewsError(null);
    api.paperReviews(id).then(({ data, requestId }) => {
      if (current) setReviews({ items: data.items, requestId });
    }, (error: unknown) => { if (current) setReviewsError(error); });
    return () => { current = false; };
  }, [api, id, reviewsRevision]);

  const attribution = receipt?.attribution_summary;
  const [latestReview, ...history] = [
    ...(attribution ? [attribution] : []),
    ...(reviews?.items.filter((item) => item.review_id !== attribution?.review_id) ?? []),
  ].sort((a, b) => b.trade_date.localeCompare(a.trade_date) || b.created_at.localeCompare(a.created_at));

  return <div className="stack">
    {dashboard && <>
      <AccountSummary dashboard={dashboard} lastTradeDate={lastTradeDate} />
      <div className="metrics-grid">
        <Metric label="现金" value={<DecimalValue raw={dashboard.cash} formatted={formatCurrency(dashboard.cash)} />} />
        <Metric label="总权益" value={<DecimalValue raw={dashboard.total_equity} formatted={formatCurrency(dashboard.total_equity)} />} />
        <Metric label="累计收益" value={<DecimalValue raw={dashboard.total_return} formatted={formatPercent(dashboard.total_return)} />} />
        <Metric label="最大回撤" value={<DecimalValue raw={dashboard.max_drawdown} formatted={formatDrawdown(dashboard.max_drawdown)} />} />
      </div>
    </>}
    <Panel title="日终撮合" beside={dashboard && <span className="tag">{dashboard.status}</span>}>
      <form onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const body = { as_of_date: String(form.get('as_of_date')), apply_risk_overlay: form.has('apply_risk_overlay') };
        void task.run(async (track) => {
          setReceipt(null);
          const result = await api.runEod(id, body, keys.for('eod/' + id, body));
          setReceipt(result.data);
          setReviewsRevision((value) => value + 1);
          track(result.requestId);
          onSettled();
          const { data, requestId } = await api.dashboard(id);
          setDashboard(data);
          setDashboardRequestId(requestId);
        });
      }}>
        <fieldset disabled={task.busy || !dashboard} className="form-row">
          <label>交易日<input name="as_of_date" type="date" required defaultValue={demo ? '2026-09-24' : ''} /></label>
          <label className="inline-field eod-overlay-option"><input type="checkbox" name="apply_risk_overlay" />
            日终结算应用最新有效风控叠加</label>
          <button type="submit" className="button primary">{task.busy ? '处理中…' : '执行日终撮合'}</button>
        </fieldset>
      </form>
      <ErrorNotice error={task.error ?? loadError} />
      {receipt && <div className="notice success" role="status">
        {receipt.as_of_date} · {receipt.settled ? '已结算' : '未结算'} · 订单 <DecimalValue raw={receipt.orders.length} formatted={formatInteger(receipt.orders.length)} /> 笔
        {' · 快照总权益 '}<DecimalValue raw={receipt.snapshot.total_equity} formatted={formatCurrency(receipt.snapshot.total_equity)} />
        {receipt.applied_overlay && <span className="tag positive receipt-overlay">风控叠加已应用 · 整体敞口&nbsp;
          <DecimalValue raw={receipt.applied_overlay.exposure_scale}
            formatted={formatPercent(receipt.applied_overlay.exposure_scale, { signed: false })} /></span>}
      </div>}
      <RequestId id={task.requestId} />
    </Panel>
    <Panel title="财搭子每日归因复盘">
      {latestReview ? <AttributionReviewCard review={latestReview} onResearch={onResearch} /> : !reviewsError &&
        <p className="empty" role="status">{reviews ? '暂无日终归因复盘。' : '正在加载日终归因复盘…'}</p>}
      {history.length > 0 && <details className="feature-details note">
        <summary>历史复盘 ({history.length})</summary>
        <div className="stack">{history.map((review) => <AttributionReviewCard key={review.review_id}
          review={review} onResearch={onResearch} />)}</div>
      </details>}
      <ErrorNotice error={reviewsError} />
      <RequestId id={reviews?.requestId ?? null} />
    </Panel>
    {dashboard && <>
      <Panel title="累计净值与基准">
        <Chart data={{ kind: 'nav', points: dashboard.nav_curve, benchmark }} label="模拟盘净值曲线" trades={dashboard.orders} />
        <RequestId id={dashboardRequestId} />
      </Panel>
      <Panel title="水下回撤"><Chart data={{ kind: 'drawdown', points: dashboard.nav_curve }} label="模拟盘水下回撤" /></Panel>
      <Panel title="持仓"><Table headers={['标的', '总份额', '可用', '冻结', '平均成本', '最新价', '市值', '浮动盈亏']}
        rows={dashboard.positions.map((p) => ({ id: p.symbol, cells: [
          p.symbol,
          <DecimalValue raw={p.total_qty} formatted={formatInteger(p.total_qty)} />,
          <DecimalValue raw={p.available_qty} formatted={formatInteger(p.available_qty)} />,
          <DecimalValue raw={p.frozen_qty} formatted={formatInteger(p.frozen_qty)} />,
          <DecimalValue raw={p.avg_cost} formatted={formatPrice(p.avg_cost)} />,
          <DecimalValue raw={p.last_price} formatted={formatPrice(p.last_price)} />,
          <DecimalValue raw={p.market_value} formatted={formatCurrency(p.market_value)} />,
          <DecimalValue raw={p.unrealized_pnl} formatted={formatCurrency(p.unrealized_pnl, { signed: true })}
            className={Number(p.unrealized_pnl) > 0 ? 'market-up' : Number(p.unrealized_pnl) < 0 ? 'market-down' : undefined} />,
        ] }))} /></Panel>
      <Panel title="订单与成交"><TradeTable trades={dashboard.orders} /></Panel>
      <Panel title="月度收益"><Heatmap returns={dashboard.monthly_returns} /></Panel>
    </>}
  </div>;
}

export function Paper({ api, keys, selectedId, demo, strategyBenchmarks, promotion, onResearch }: {
  api: Api; keys: ReturnType<typeof createIdempotencyKeys>; selectedId: string; demo: boolean;
  strategyBenchmarks: Record<string, string>;
  promotion: { portfolioId: string; requestId: string | null } | null;
  onResearch: (prompt: string) => void;
}) {
  const [items, setItems] = useState<PortfolioItem[]>([]);
  const [selection, setSelection] = useState(selectedId);
  const [revision, setRevision] = useState(0);
  const [listState, setListState] = useState<{ error: unknown; requestId: string | null } | null>(null);
  useEffect(() => {
    let current = true;
    api.portfolios().then(({ data, requestId }) => {
      if (!current) return;
      setItems(data.items);
      setListState({ requestId, error: null });
    }, (error) => { if (current) setListState({ requestId: null, error }); });
    return () => { current = false; };
  }, [api, revision]);
  const selected = items.find((item) => item.portfolio_id === selection) ?? items[0];
  const id = selected?.portfolio_id ?? selectedId;
  return <div className="stack">
    <Panel title="模拟账户">
      {promotion?.portfolioId === id && <div className="notice success" role="status">已上架模拟账户 <code>{id}</code>
        <RequestId id={promotion.requestId} />
      </div>}
      {items.length ? <div className="form-row">
        <label>账户<select value={id} onChange={(event) => setSelection(event.target.value)}>
          {items.map((item) => <option key={item.portfolio_id} value={item.portfolio_id}>{item.strategy_name} · {item.portfolio_id}</option>)}
        </select></label>
        <p className="muted">最近交易日 {selected?.last_trade_date ?? '—'}</p>
      </div> : <p className="empty">{listState ? '暂无可选择的模拟账户。' : '正在加载模拟账户…'}</p>}
      <ErrorNotice error={listState?.error} />
      <RequestId id={listState?.requestId ?? null} />
    </Panel>
    {id && <Account key={id} api={api} id={id} demo={demo} keys={keys} lastTradeDate={selected?.last_trade_date}
      benchmark={selected && strategyBenchmarks[selected.strategy_id]} onSettled={() => setRevision((value) => value + 1)}
      onResearch={onResearch} />}
  </div>;
}
