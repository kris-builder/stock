import { useEffect, useRef, useState } from 'react';
import { AreaSeries, CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries } from 'lightweight-charts';
import type { MouseEventParams, SeriesMarker, Time } from 'lightweight-charts';
import type { Bar, NavPoint, TradeRecord } from './contract';

const color = { teal: '#59d7b4', blue: '#83aaff', red: '#f28698', amber: '#f1bd72' };

export function makeMarkers(dates: string[], trades: TradeRecord[]): SeriesMarker<Time>[] {
  const validDates = new Set(dates);
  return trades.filter((trade) => validDates.has(trade.trade_date))
    .sort((a, b) => a.trade_date.localeCompare(b.trade_date))
    .map((trade) => ({
      time: trade.trade_date,
      position: trade.side === 'BUY' ? 'belowBar' : 'aboveBar',
      color: trade.status === 'REJECTED' ? color.amber : trade.side === 'BUY' ? color.teal : color.red,
      shape: trade.status === 'REJECTED' ? 'circle' : trade.side === 'BUY' ? 'arrowUp' : 'arrowDown',
      text: trade.status === 'REJECTED' ? 'REJECTED · ' + (trade.reject_reason ?? '—') : trade.side,
    }));
}

const noTrades: TradeRecord[] = [];

type ChartProps = { kind: 'candles'; bars: Bar[] }
  | { kind: 'nav' | 'drawdown'; points: NavPoint[]; benchmark?: string };

export function Chart({ data, trades = noTrades, label }: { data: ChartProps; trades?: TradeRecord[]; label: string }) {
  const container = useRef<HTMLDivElement>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const rows = data.kind === 'candles' ? data.bars : data.points;
  const active = rows.find((row) => row.trade_date === cursor) ?? rows.at(-1);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const chart = createChart(element, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#111b2b' }, textColor: '#a5b5ca', attributionLogo: true },
      grid: { vertLines: { color: '#1a2a3c' }, horzLines: { color: '#1a2a3c' } },
      timeScale: { borderColor: '#2a3b51' },
      rightPriceScale: { borderColor: '#2a3b51' },
    });
    // Lightweight Charts takes numbers for coordinates. Readouts use the original DTO strings.
    if (data.kind === 'candles') {
      const series = chart.addSeries(CandlestickSeries, {
        upColor: color.red, downColor: color.teal, borderVisible: false, wickUpColor: color.red,
        wickDownColor: color.teal, priceFormat: { type: 'price', precision: 3, minMove: 0.001 },
      });
      series.setData(data.bars.map((bar) => ({
        time: bar.trade_date, open: Number(bar.open), high: Number(bar.high),
        low: Number(bar.low), close: Number(bar.close),
      })).sort((a, b) => a.time.localeCompare(b.time)));
      createSeriesMarkers(series, makeMarkers(data.bars.map((bar) => bar.trade_date), trades));
    } else {
      const points = [...data.points].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
      if (data.kind === 'nav') {
        const equity = chart.addSeries(LineSeries, { color: color.teal, lineWidth: 2, priceLineVisible: false });
        equity.setData(points.map((point) => ({ time: point.trade_date, value: Number(point.equity) })));
        const benchmark = chart.addSeries(LineSeries, { color: color.blue, lineWidth: 2, priceLineVisible: false });
        benchmark.setData(points.map((point) => ({ time: point.trade_date, value: Number(point.benchmark_equity) })));
        createSeriesMarkers(equity, makeMarkers(points.map((point) => point.trade_date), trades));
      } else {
        const drawdown = chart.addSeries(AreaSeries, {
          lineColor: color.red, topColor: '#622f49', bottomColor: '#33263a', lineWidth: 2,
          priceLineVisible: false, priceFormat: { type: 'price', precision: 4, minMove: 0.0001 },
        });
        drawdown.setData(points.map((point) => ({ time: point.trade_date, value: Number(point.drawdown) })));
      }
    }
    const readCrosshair = ({ time }: MouseEventParams) => setCursor(typeof time === 'string' ? time : null);
    chart.subscribeCrosshairMove(readCrosshair);
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [data, trades]);

  if (!active) return <p className="empty">暂无可绘制的数据。</p>;
  return <figure className="chart">
    <figcaption className="chart-legend"><time>{active.trade_date}</time>
      {'open' in active
        ? <>开 <b>{active.open}</b> 高 <b>{active.high}</b> 低 <b>{active.low}</b> 收 <b>{active.close}</b></>
        : data.kind === 'drawdown' ? <>回撤 <b className="negative">{active.drawdown}</b></>
        : <>权益 <b className="positive">{active.equity}</b> {data.kind === 'nav' && data.benchmark ? data.benchmark : '基准'} <b className="benchmark">{active.benchmark_equity}</b></>}
    </figcaption>
    <div ref={container} className={data.kind === 'drawdown' ? 'chart-canvas short' : 'chart-canvas'} aria-label={label} />
  </figure>;
}
