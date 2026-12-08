import { useEffect, useState } from 'react';
import type { Api } from './api';
import type { BacktestReport, BarsResponse, MonthlyReturn, StrategyDetail, TradeRecord } from './contract';
import { Chart } from './charts';
import { ErrorNotice, Metric, Panel, RequestId, Table, useTask } from './ui';

export function TradeTable({ trades }: { trades: TradeRecord[] }) {
  return <Table headers={['订单编号', '交易日', '标的', '方向', '申报', '成交', '价格', '佣金', '滑点', '状态', '拒单原因']}
    rows={trades.map((t) => ({ id: t.order_id, cells: [
      t.order_id, t.trade_date, t.symbol, t.side, t.requested_qty, t.filled_qty, t.price,
      t.commission, t.slippage, <span className={t.status === 'REJECTED' ? 'negative' : 'positive'}>{t.status}</span>,
      t.reject_reason ?? '—',
    ] }))} />;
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
      return value === undefined ? '—' : <span className={'heat ' + heatTone(value)}>{value}</span>;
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

export function Diagnostics({ api, strategy, report }: { api: Api; strategy: StrategyDetail; report: BacktestReport }) {
  const { walk_forward: walk, robustness, metrics } = report;
  const benchmark = strategy.benchmark_symbol;
  return <div className="stack">
    <div className="metrics-grid">
      <Metric label="累计收益" value={metrics.total_return} />
      <Metric label="夏普比率" value={metrics.sharpe_ratio} />
      <Metric label="最大回撤" value={metrics.max_drawdown} />
      <Metric label="试错次数" value={report.trials_count} />
    </div>
    <div className="notice risk"><strong>多重检验风险</strong> · 策略族已尝试 {report.trials_count} 次。反复试参会增加偶然跑赢的概率。</div>
    <Panel title="回测权益与基准" beside={<span className="tag">{report.status}</span>}>
      <Chart data={{ kind: 'nav', points: report.equity_curve, benchmark }} trades={report.trades} label="报告权益与基准曲线" />
    </Panel>
    <Panel title="水下回撤"><Chart data={{ kind: 'drawdown', points: report.equity_curve }} label="回测水下回撤" /></Panel>
    <ReportCandles key={report.report_id} api={api} report={report} universe={strategy.universe} />
    <Panel title="Walk-Forward 样本外">
      {walk ? <>
        <div className="metrics-grid inner">
          <Metric label="OOS 年化收益" value={walk.oos_metrics.annualized_return} />
          <Metric label={benchmark + ' 基准年化收益'} value={walk.oos_metrics.benchmark_annualized_return} />
          <Metric label="OOS 超额年化收益" value={walk.oos_metrics.excess_annualized_return} />
          <Metric label="OOS 夏普比率" value={walk.oos_metrics.sharpe_ratio} />
        </div>
        <Table headers={['窗口', '样本内', '样本外', 'OOS 夏普', 'OOS 收益', 'OOS 最大回撤']}
          rows={walk.folds.map((fold) => ({ id: fold.fold_index, cells: [
            fold.fold_index, fold.is_start + ' ~ ' + fold.is_end, fold.oos_start + ' ~ ' + fold.oos_end,
            fold.oos_sharpe, fold.oos_return, fold.oos_max_drawdown,
          ] }))} />
        <p className="muted note">当前契约提供 OOS 窗口指标和年化基准。逐日 OOS 拼接曲线待数据接口支持。</p>
      </> : <p className="empty">此报告没有 Walk-Forward 结果。</p>}
    </Panel>
    <div className="split-grid">
      <Panel title="分市况拆解"><Table headers={['市况', '天数', '收益', '最大回撤']}
        rows={(walk?.regime_breakdown ?? []).map((row) => ({
          id: row.regime, cells: [row.regime, row.days, row.return_pct, row.max_drawdown],
        }))} /></Panel>
      <Panel title="参数稳健性 ±10%" beside={robustness && <span className="tag">{robustness.passed ? '通过' : '未通过'}</span>}>
        {robustness && <p className="muted">基准夏普 <strong>{robustness.baseline_sharpe}</strong></p>}
        <Table headers={['参数', '扰动', '扰动后值', 'OOS 夏普', 'OOS 收益', '夏普降幅']} rows={(robustness?.perturbations ?? []).map((p, index) => ({
          id: index, cells: [p.param, p.delta_pct + '%', p.perturbed_value, p.oos_sharpe, p.oos_return, p.sharpe_drop_pct],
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
