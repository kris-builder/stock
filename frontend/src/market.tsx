import { useEffect, useState } from 'react';
import type { Api, createIdempotencyKeys } from './api';
import { Chart } from './charts';
import type { Adjust, AnomaliesResponse, AnomalyItem, BarsQuery, BarsResponse, MarketSyncResponse } from './contract';
import { formatDrawdown, formatInteger, formatPercent, formatRatio } from './format';
import { DecimalValue, ErrorNotice, Panel, RequestId, useTask } from './ui';
import { etfs } from './universe';

const anomalyLabels: Record<AnomalyItem['anomaly_type'], string> = {
  PRICE_SPIKE: '价格急涨', PRICE_DROP: '价格急跌', VOLUME_SURGE: '成交放量', DRAWDOWN_ALERT: '回撤预警',
};

export function AnomalyRadar({ data, onResearch }: { data: AnomaliesResponse; onResearch: (prompt: string) => void }) {
  return <>
    <p className="muted">扫描日期 <time>{data.as_of_date}</time></p>
    {data.items.length === 0 && <p className="empty">该交易日暂无异动。</p>}
    <ul className="feature-grid">
      {data.items.map((item) => {
        const subject = item.symbol ?? '组合账户';
        const volume = item.anomaly_type === 'VOLUME_SURGE';
        const metric = volume ? formatRatio(item.metric_value, 'x') : item.anomaly_type === 'DRAWDOWN_ALERT'
          ? formatDrawdown(item.metric_value) : formatPercent(item.metric_value);
        const threshold = volume ? formatRatio(item.threshold, 'x') : formatPercent(item.threshold, { signed: false });
        return <li className="feature-card" key={JSON.stringify([item.symbol, item.trade_date, item.portfolio_id, item.anomaly_type])}>
          <div className="timeline-heading"><strong>{subject}</strong>
            <span className="tag" title={item.anomaly_type}>{anomalyLabels[item.anomaly_type]}</span>
            <span className={'tag ' + (item.severity === 'HIGH' ? 'negative' : '')}>{item.severity === 'HIGH' ? '高' : '中'}风险</span>
          </div>
          <p>{item.summary}</p>
          <p className="muted">实测 <DecimalValue raw={item.metric_value} formatted={metric} />
            {' · 阈值 '}<DecimalValue raw={item.threshold} formatted={threshold} /></p>
          <button className="button secondary" type="button" onClick={() => onResearch(item.suggested_prompt)}
            aria-label={subject + ' ' + anomalyLabels[item.anomaly_type] + '：用此线索发起研发'}>用此线索发起研发</button>
        </li>;
      })}
    </ul>
  </>;
}

export function Market({ api, keys, demo, onResearch }: {
  api: Api; keys: ReturnType<typeof createIdempotencyKeys>; demo: boolean; onResearch: (prompt: string) => void;
}) {
  const [result, setResult] = useState<BarsResponse | null>(null);
  const [receipt, setReceipt] = useState<MarketSyncResponse | null>(null);
  const [syncId, setSyncId] = useState<string | null>(null);
  const [demoRequestId, setDemoRequestId] = useState<string | null>(null);
  const [demoError, setDemoError] = useState<unknown>(null);
  const [radar, setRadar] = useState<{ data: AnomaliesResponse; requestId: string | null } | null>(null);
  const [radarError, setRadarError] = useState<unknown>(null);
  const [radarRevision, setRadarRevision] = useState(0);
  const task = useTask();

  useEffect(() => {
    if (!demo) return;
    let current = true;
    api.bars({ symbol: '510300.SH', start_date: '2026-09-01', end_date: '2026-09-24', adjust: 'qfq' })
      .then(({ data, requestId }) => {
        if (current) {
          setResult((existing) => existing ?? data);
          setDemoRequestId(requestId);
        }
      }, (error: unknown) => { if (current) setDemoError(error); });
    return () => { current = false; };
  }, [api, demo]);

  useEffect(() => {
    let current = true;
    setRadarError(null);
    api.marketAnomalies().then((result) => { if (current) setRadar(result); },
      (error: unknown) => { if (current) setRadarError(error); });
    return () => { current = false; };
  }, [api, radarRevision]);

  return <div className="stack">
    <Panel title="行情数仓" beside={<span className="tag">CN_ETF</span>}>
      <form onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const query: BarsQuery = {
          symbol: String(form.get('symbol')), start_date: String(form.get('start_date')),
          end_date: String(form.get('end_date')), adjust: form.get('adjust') as Adjust,
        };
        const sync = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'sync';
        void task.run(async (track) => {
          setResult(null);
          setReceipt(null);
          setSyncId(null);
          setDemoRequestId(null);
          setDemoError(null);
          if (sync) {
            const body = { symbols: [query.symbol], start_date: query.start_date, end_date: query.end_date };
            const response = await api.sync(body, keys.for('sync', body));
            keys.complete('sync', body);
            setReceipt(response.data);
            setSyncId(response.requestId);
            setRadarRevision((value) => value + 1);
          }
          const response = await api.bars(query);
          setResult(response.data);
          track(response.requestId);
        });
      }}>
        <fieldset className="form-row" disabled={task.busy}>
          <label>标的<select name="symbol">{etfs.map(([symbol, name]) => <option key={symbol} value={symbol}>{symbol} · {name}</option>)}</select></label>
          <label>开始日期<input name="start_date" type="date" defaultValue={demo ? '2026-09-01' : '2024-01-01'} required /></label>
          <label>结束日期<input name="end_date" type="date" defaultValue={demo ? '2026-09-24' : '2025-12-31'} required /></label>
          <label>复权<select name="adjust"><option value="qfq">前复权</option><option value="raw">不复权</option></select></label>
          <div className="button-row"><button className="button secondary" type="submit">查询 K 线</button>
            <button className="button primary" type="submit" value="sync">同步行情</button></div>
        </fieldset>
      </form>
      {task.busy && <p className="muted" role="status">正在请求行情…</p>}
      <ErrorNotice error={task.error ?? demoError} />
      {receipt && <div className="notice success" role="status">
        已同步 {receipt.synced_symbols.join('、')} · 新增 <DecimalValue raw={receipt.inserted_rows} formatted={formatInteger(receipt.inserted_rows)} />
        {' · 更新 '}<DecimalValue raw={receipt.updated_rows} formatted={formatInteger(receipt.updated_rows)} />
        {' · 最新交易日 '}{receipt.latest_trade_date ?? '—'} · 数据源 {receipt.source_used}
        <RequestId id={syncId} />
      </div>}
    </Panel>
    <Panel title="盘后异动雷达" beside={<button className="button secondary" type="button"
      onClick={() => setRadarRevision((value) => value + 1)}>刷新异动</button>}>
      {radar && <AnomalyRadar data={radar.data} onResearch={onResearch} />}
      {!radar && !radarError && <p className="empty" role="status">正在加载异动…</p>}
      <ErrorNotice error={radarError} />
      <RequestId id={radar?.requestId ?? null} />
    </Panel>
    <Panel title={result ? result.symbol + ' 日线' : 'ETF 日线'}
      beside={result && <span className="tag">{result.adjust === 'qfq' ? '前复权' : '不复权'}</span>}>
      {result ? <Chart data={{ kind: 'candles', bars: result.bars }} label={result.symbol + ' ETF 日线'} />
        : <p className="empty">选择标的和日期后查询日线。</p>}
      <RequestId id={task.requestId ?? demoRequestId} />
    </Panel>
  </div>;
}
