import { useEffect, useState } from 'react';
import type { Api } from './api';
import type { BacktestReport, BarsResponse, MonthlyReturn, OrderStatus, StrategyDetail, TradeRecord } from './contract';
import { Chart } from './charts';
import { formatCurrency, formatDrawdown, formatInteger, formatPercent, formatPrice, formatRatio } from './format';
import { DecimalValue, ErrorNotice, Metric, Panel, RequestId, Table, useTask } from './ui';

const tradePageSize = 25;

export function paginateTrades(trades: TradeRecord[], symbol: string, status: '' | OrderStatus, page: number) {
  const filtered = trades.filter((trade) => (!symbol || trade.symbol === symbol) && (!status || trade.status === status));
  const pages = Math.max(1, Math.ceil(filtered.length / tradePageSize));
  const currentPage = Math.min(page, pages);
  return {
    rows: filtered.slice((currentPage - 1) * tradePageSize, currentPage * tradePageSize),
    total: filtered.length, pages, currentPage,
  };
}

export function TradeTable({ trades }: { trades: TradeRecord[] }) {
  const symbols = [...new Set(trades.map((trade) => trade.symbol))].sort();
  const [symbol, setSymbol] = useState('');
  const [status, setStatus] = useState<'' | OrderStatus>('');
  const [paging, setPaging] = useState({ trades, page: 1 });
  const selectedSymbol = symbols.includes(symbol) ? symbol : '';
  if (paging.trades !== trades) setPaging({ trades, page: 1 });
  const { rows, total, pages, currentPage } = paginateTrades(trades, selectedSymbol, status, paging.trades === trades ? paging.page : 1);
  const goToPage = (page: number) => setPaging({ trades, page });
  return <div className="trade-table">
    <div className="form-row">
      <label>标的<select value={selectedSymbol} onChange={(event) => { setSymbol(event.target.value); goToPage(1); }}>
        <option value="">全部标的</option>
        {symbols.map((value) => <option key={value}>{value}</option>)}
      </select></label>
      <label>状态<select value={status} onChange={(event) => { setStatus(event.target.value as '' | OrderStatus); goToPage(1); }}>
        <option value="">全部</option><option>FILLED</option><option>REJECTED</option>
      </select></label>
    </div>
    <Table headers={['订单编号', '交易日', '标的', '方向', '申报', '成交', '价格', '佣金', '滑点', '状态', '拒单原因']}
      empty={trades.length ? '没有符合筛选条件的交易。' : '暂无记录。'}
      rows={rows.map((t) => ({ id: t.order_id, cells: [
        t.order_id, t.trade_date, t.symbol, t.side,
        <DecimalValue raw={t.requested_qty} formatted={formatInteger(t.requested_qty)} />,
        <DecimalValue raw={t.filled_qty} formatted={formatInteger(t.filled_qty)} />,
        <DecimalValue raw={t.price} formatted={formatPrice(t.price)} />,
        <DecimalValue raw={t.commission} formatted={formatCurrency(t.commission)} />,
        <DecimalValue raw={t.slippage} formatted={formatCurrency(t.slippage)} />,
        <span className={t.status === 'REJECTED' ? 'negative' : 'positive'}>{t.status}</span>, t.reject_reason ?? '—',
      ] }))} />
    {trades.length > 0 && <div className="trade-pagination pills">
      <button type="button" disabled={currentPage === 1} onClick={() => goToPage(currentPage - 1)}>上一页</button>
      <span aria-live="polite">第 {formatInteger(currentPage)} / {formatInteger(pages)} 页 · 共 {formatInteger(total)} 条</span>
      <button type="button" disabled={currentPage === pages} onClick={() => goToPage(currentPage + 1)}>下一页</button>
    </div>}
  </div>;
}

function heatTone(value: string) {
  if (!/[1-9]/.test(value)) return 'neutral';
  return value.startsWith('-') ? 'loss' : 'gain';
}

export function Heatmap({ returns }: { returns: MonthlyReturn[] }) {
  const years = [...new Set(returns.map(({ year }) => year))].sort((a, b) => b - a);
  const months = Array.from({ length: 12 }, (_, index) => index + 1);
  return <Table headers={['年份', ...months.map((month) => month + ' 月')]} empty="暂无月度收益。"
    rows={years.map((year) => ({ id: year, cells: [year, ...months.map((month) => {
      const value = returns.find((entry) => entry.year === year && entry.month === month)?.return_pct;
      return value === undefined ? '—' : <DecimalValue raw={value} formatted={formatPercent(value)} className={'heat ' + heatTone(value)} />;
    })] }))} />;
}

function ReportCandles({ api, report, universe }: { api: Api; report: BacktestReport; universe: string[] }) {
  const symbols = [...new Set([...report.trades.map((trade) => trade.symbol), ...universe])];
  const [selection, setSelection] = useState('');
  const symbol = symbols.includes(selection) ? selection : symbols[0];
  const [result, setResult] = useState<BarsResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [requestId, setRequestId] = useState<string | null>(null);
  const dates = report.equity_curve.map(({ trade_date }) => trade_date).sort();
  const start_date = dates[0];
  const end_date = dates.at(-1);
  useEffect(() => {
    if (!symbol || !start_date || !end_date) return;
    let current = true;
    api.bars({ symbol, start_date, end_date, adjust: 'raw' }).then(({ data, requestId }) => {
      if (!current) return;
      setResult(data);
      setRequestId(requestId);
    }, (error) => { if (current) setError(error); });
    return () => { current = false; };
  }, [api, symbol, start_date, end_date]);

  return <Panel title="交易标记 · 不复权日线" beside={symbols.length > 0 && <label className="inline-field">标的
    <select value={symbol} onChange={(event) => {
      setError(null); setResult(null); setRequestId(null); setSelection(event.target.value);
    }}>{symbols.map((value) => <option key={value}>{value}</option>)}</select>
  </label>}>
    <ErrorNotice error={error} />
    {result ? <Chart data={{ kind: 'candles', bars: result.bars }} label="回测交易 K 线"
      trades={report.trades.filter((trade) => trade.symbol === symbol)} />
      : !error && <p className="empty">{symbol && start_date ? '正在加载日线…' : '报告缺少可查询日线的标的或交易日期。'}</p>}
    <RequestId id={requestId} />
  </Panel>;
}

const gateReasonLabels: Record<string, string> = {
  'OOS Sharpe < 0.8 and OOS annualized excess return <= 0': '样本外夏普低于 0.8，且年化收益未跑赢基准。',
  'OOS maximum drawdown > 0.15': '样本外最大回撤超过 15%。',
  'OOS parameter robustness failed': '参数扰动后的表现未通过稳健性门禁。',
  'OOS filled trades < 6': '样本外成交少于 6 笔。',
};

export function canPromoteReport(strategy: StrategyDetail, report: BacktestReport | null): boolean {
  if (strategy.status !== 'VERIFIED' || report?.status !== 'VERIFIED' || !report.gate?.passed) return false;
  const version = strategy.versions.find(({ version_id }) => version_id === report.version_id);
  return version !== undefined && strategy.versions.every(({ version_no }) => version_no <= version.version_no);
}

export function StrategySummary({ strategy, report }: { strategy: StrategyDetail; report: BacktestReport }) {
  const metrics = report.walk_forward?.oos_metrics;
  const robustness = report.robustness;
  const gate = report.gate;
  const status = gate?.passed ? '门禁通过' : gate ? '门禁未通过' : '待样本外验证';
  const mayPromote = canPromoteReport(strategy, report);
  const drawdown = metrics?.max_drawdown;
  const capResult = drawdown == null ? '' : Math.abs(Number(drawdown)) > 0.15 ? '超过' : '未超过';
  const excess = metrics?.excess_annualized_return;
  return <Panel title="策略诊断摘要" className="summary-card" beside={<span className={'tag ' + (gate?.passed ? 'positive' : gate ? 'negative' : '')}>{status}</span>}>
    {metrics ? <p>样本外夏普比率 <DecimalValue raw={metrics.sharpe_ratio} formatted={formatRatio(metrics.sharpe_ratio)} />
      ，策略年化收益 <DecimalValue raw={metrics.annualized_return} formatted={formatPercent(metrics.annualized_return)} />
      ，{strategy.benchmark_symbol} 基准年化收益 <DecimalValue raw={metrics.benchmark_annualized_return} formatted={formatPercent(metrics.benchmark_annualized_return)} />
      ，超额年化收益 <DecimalValue raw={excess} formatted={formatPercent(excess)} />
      。样本外最大回撤 <DecimalValue raw={drawdown} formatted={formatDrawdown(drawdown)} /> {capResult} 15% 上限。</p>
      : <p>完成 Walk-Forward 回测后可查看样本外收益、基准表现和回撤。</p>}
    <p>参数稳健性{robustness ? (robustness.passed ? '通过' : '未通过') : '待验证'}。
      {strategy.status === 'PAPER_ACTIVE' ? '此策略已上架模拟盘。'
        : mayPromote ? '已通过样本外门禁，可直接点击上方「上架模拟盘」。'
          : gate?.passed ? '请确认当前版本状态，再运行 Walk-Forward 验证。'
            : gate?.reasons.length ? '请处理门禁问题后重新回测。' : '请运行 Walk-Forward 回测，确认晋升门禁结果。'}</p>
    {gate && !gate.passed && gate.reasons.length > 0 &&
      <ul>{gate.reasons.map((reason, index) => <li key={index}>{gateReasonLabels[reason] ?? reason}</li>)}</ul>}
  </Panel>;
}

export function Diagnostics({ api, strategy, report }: { api: Api; strategy: StrategyDetail; report: BacktestReport }) {
  const { walk_forward: walk, robustness, metrics } = report;
  const benchmark = strategy.benchmark_symbol;
  return <div className="stack">
    <StrategySummary strategy={strategy} report={report} />
    <div className="metrics-grid">
      <Metric label="累计收益" value={<DecimalValue raw={metrics.total_return} formatted={formatPercent(metrics.total_return)} />} />
      <Metric label="夏普比率" value={<DecimalValue raw={metrics.sharpe_ratio} formatted={formatRatio(metrics.sharpe_ratio)} />} />
      <Metric label="最大回撤" value={<DecimalValue raw={metrics.max_drawdown} formatted={formatDrawdown(metrics.max_drawdown)} />} />
      <Metric label="试错次数" value={<DecimalValue raw={report.trials_count} formatted={formatInteger(report.trials_count)} />} />
    </div>
    <div className="notice risk"><strong>多重检验风险</strong> · 策略族已尝试 <DecimalValue raw={report.trials_count} formatted={formatInteger(report.trials_count)} /> 次。反复试参会增加偶然跑赢的概率。</div>
    <Panel title="回测权益与基准" beside={<span className="tag">{report.status}</span>}>
      <Chart data={{ kind: 'nav', points: report.equity_curve, benchmark }} trades={report.trades} label="报告权益与基准曲线" />
    </Panel>
    <Panel title="水下回撤"><Chart data={{ kind: 'drawdown', points: report.equity_curve }} label="回测水下回撤" /></Panel>
    <ReportCandles key={report.report_id} api={api} report={report} universe={strategy.universe} />
    <Panel title="Walk-Forward 样本外">
      {walk ? <>
        <div className="metrics-grid inner">
          <Metric label="OOS 年化收益" value={<DecimalValue raw={walk.oos_metrics.annualized_return} formatted={formatPercent(walk.oos_metrics.annualized_return)} />} />
          <Metric label={benchmark + ' 基准年化收益'} value={<DecimalValue raw={walk.oos_metrics.benchmark_annualized_return} formatted={formatPercent(walk.oos_metrics.benchmark_annualized_return)} />} />
          <Metric label="OOS 超额年化收益" value={<DecimalValue raw={walk.oos_metrics.excess_annualized_return} formatted={formatPercent(walk.oos_metrics.excess_annualized_return)} />} />
          <Metric label="OOS 夏普比率" value={<DecimalValue raw={walk.oos_metrics.sharpe_ratio} formatted={formatRatio(walk.oos_metrics.sharpe_ratio)} />} />
        </div>
        <Table headers={['窗口', '样本内', '样本外', 'OOS 夏普', 'OOS 收益', 'OOS 最大回撤']}
          rows={walk.folds.map((fold) => ({ id: fold.fold_index, cells: [
            <DecimalValue raw={fold.fold_index} formatted={formatInteger(fold.fold_index)} />, fold.is_start + ' ~ ' + fold.is_end, fold.oos_start + ' ~ ' + fold.oos_end,
            <DecimalValue raw={fold.oos_sharpe} formatted={formatRatio(fold.oos_sharpe)} />,
            <DecimalValue raw={fold.oos_return} formatted={formatPercent(fold.oos_return)} />,
            <DecimalValue raw={fold.oos_max_drawdown} formatted={formatDrawdown(fold.oos_max_drawdown)} />,
          ] }))} />
        <p className="muted note">当前契约提供 OOS 窗口指标和年化基准。逐日 OOS 拼接曲线待数据接口支持。</p>
      </> : <p className="empty">此报告没有 Walk-Forward 结果。</p>}
    </Panel>
    <div className="split-grid">
      <Panel title="分市况拆解"><Table headers={['市况', '天数', '收益', '最大回撤']}
        rows={(walk?.regime_breakdown ?? []).map((row, index) => ({
          id: row.regime + '-' + index, cells: [
            row.regime, <DecimalValue raw={row.days} formatted={formatInteger(row.days, ' 天')} />,
            <DecimalValue raw={row.return_pct} formatted={formatPercent(row.return_pct)} />,
            <DecimalValue raw={row.max_drawdown} formatted={formatDrawdown(row.max_drawdown)} />,
          ],
        }))} /></Panel>
      <Panel title="参数稳健性 ±10%" beside={robustness && <span className="tag">{robustness.passed ? '通过' : '未通过'}</span>}>
        {robustness && <p className="muted">基准夏普 <DecimalValue raw={robustness.baseline_sharpe} formatted={formatRatio(robustness.baseline_sharpe)} /></p>}
        <Table headers={['参数', '扰动', '扰动后值', 'OOS 夏普', 'OOS 收益', '夏普降幅']} rows={(robustness?.perturbations ?? []).map((p, index) => ({
          id: index, cells: [
            p.param, <DecimalValue raw={p.delta_pct} formatted={formatPercent(p.delta_pct / 100, { decimals: 0 })} />,
            <DecimalValue raw={p.perturbed_value} formatted={formatRatio(p.perturbed_value)} />,
            <DecimalValue raw={p.oos_sharpe} formatted={formatRatio(p.oos_sharpe)} />,
            <DecimalValue raw={p.oos_return} formatted={formatPercent(p.oos_return)} />,
            <DecimalValue raw={p.sharpe_drop_pct} formatted={formatPercent(Number(p.sharpe_drop_pct) / 100, { signed: false })} />,
          ],
        }))} />
      </Panel>
    </div>
    <Panel title="月度收益热力图"><Heatmap returns={report.monthly_returns} /></Panel>
    <Panel title="逐笔成交与拒单"><TradeTable trades={report.trades} /></Panel>
  </div>;
}

export function BacktestForm({ api, strategy, onReport }: {
  api: Api; strategy: StrategyDetail; onReport: (report: BacktestReport, requestId: string | null) => void;
}) {
  const task = useTask();
  return <details className="panel backtest"><summary>运行回测</summary>
    <form className="form-row" onSubmit={(event) => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      void task.run(async () => {
        const { data, requestId } = await api.backtest(strategy.strategy_id, {
          version_id: String(form.get('version_id')),
          start_date: String(form.get('start_date')),
          end_date: String(form.get('end_date')),
          initial_cash: String(form.get('initial_cash')),
          walk_forward: form.has('walk_forward'),
        });
        onReport(data, requestId);
      });
    }}>
      <fieldset className="form-row" disabled={task.busy}>
        <label>版本<select name="version_id" required defaultValue={strategy.latest_report?.version_id ?? strategy.versions.at(-1)?.version_id}>
          {strategy.versions.map(({ version_id, version_no }) => <option key={version_id} value={version_id}>v{version_no}</option>)}
        </select></label>
        <label>开始日期<input name="start_date" type="date" required /></label>
        <label>结束日期<input name="end_date" type="date" required /></label>
        <label>初始资金<input name="initial_cash" required defaultValue="100000.00" inputMode="decimal" pattern="[0-9]+([.][0-9]+)?" /></label>
        <label className="inline-field"><input type="checkbox" name="walk_forward" /> Walk-Forward</label>
        <button className="button primary" type="submit" disabled={!strategy.versions.length}>{task.busy ? '回测中…' : '开始回测'}</button>
      </fieldset>
    </form>
    <ErrorNotice error={task.error} />
  </details>;
}
