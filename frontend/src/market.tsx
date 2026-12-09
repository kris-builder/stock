import { useEffect, useState } from 'react';
import type { Api, createIdempotencyKeys } from './api';
import { Chart } from './charts';
import type { Adjust, BarsQuery, BarsResponse, MarketSyncResponse } from './contract';
import { formatInteger } from './format';
import { DecimalValue, ErrorNotice, Panel, RequestId, useTask } from './ui';
import { etfs } from './universe';

export function Market({ api, keys, demo }: { api: Api; keys: ReturnType<typeof createIdempotencyKeys>; demo: boolean }) {
  const [result, setResult] = useState<BarsResponse | null>(null);
  const [receipt, setReceipt] = useState<MarketSyncResponse | null>(null);
  const [syncId, setSyncId] = useState<string | null>(null);
  const [demoRequestId, setDemoRequestId] = useState<string | null>(null);
  const [demoError, setDemoError] = useState<unknown>(null);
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
    <Panel title={result ? result.symbol + ' 日线' : 'ETF 日线'}
      beside={result && <span className="tag">{result.adjust === 'qfq' ? '前复权' : '不复权'}</span>}>
      {result ? <Chart data={{ kind: 'candles', bars: result.bars }} label={result.symbol + ' ETF 日线'} />
        : <p className="empty">选择标的和日期后查询日线。</p>}
      <RequestId id={task.requestId ?? demoRequestId} />
    </Panel>
  </div>;
}
