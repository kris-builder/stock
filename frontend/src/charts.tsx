import { useEffect, useMemo, useRef, useState } from 'react';
import { CandlestickSeries, ColorType, createChart, HistogramSeries, LineSeries } from 'lightweight-charts';
import type { IChartApi, ISeriesApi, MouseEventParams } from 'lightweight-charts';
import type { DailyBar as Bar } from './copilot-contract';
import { formatPercent, formatPrice, formatVolume } from './format';
import { DecimalValue } from './ui';

const up = '#ef4444';
const down = '#22c55e';
const maPeriods = [5, 10, 20, 60] as const;
const maColors = { 5: '#f1bd72', 10: '#c4a2ff', 20: '#83aaff', 60: '#59d7b4' };
type MaPeriod = typeof maPeriods[number];

function sortByDate<T extends { trade_date: string }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
}

export function computeMA(bars: Bar[], period: number): Array<{ time: string; value: number }> {
  if (!Number.isInteger(period) || period < 1) return [];
  const sorted = sortByDate(bars);
  const averages = [];
  let sum = 0;
  for (const [index, bar] of sorted.entries()) {
    sum += Number(bar.close);
    if (index >= period) sum -= Number(sorted[index - period].close);
    if (index >= period - 1) averages.push({ time: bar.trade_date, value: sum / period });
  }
  return averages;
}

const ranges = { '1M': 22, '3M': 66, '6M': 132, '1Y': 250, ALL: Infinity };
type DateRange = keyof typeof ranges;
const candleRanges: DateRange[] = ['1M', '3M', '6M', '1Y', 'ALL'];
type ChartProps = { data: { kind: 'candles'; bars: Bar[] }; label: string };

function showRange(chart: IChartApi, length: number, count: number) {
  const scale = chart.timeScale();
  const visibleBars = Math.min(length, count) + 6;
  const width = scale.width();
  // Temporarily allow tighter spacing when the selected window needs it.
  if (width > 0) scale.applyOptions({ minBarSpacing: Math.min(3, width / visibleBars) });
  if (length <= count) scale.fitContent();
  else scale.setVisibleLogicalRange({ from: length - count, to: length + 5 });
}

export function Chart({ data, label }: ChartProps) {
  const bars = useMemo(() => sortByDate(data.bars), [data.bars]);
  const dates = useMemo(() => bars.map((bar) => bar.trade_date), [bars]);
  const averages = useMemo(() => maPeriods.map((period) => computeMA(bars, period)), [bars]);
  const container = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const maSeries = useRef<ISeriesApi<'Line'>[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [selectedRange, setSelectedRange] = useState<{ dates: string[]; range: DateRange } | null>(null);
  const [activeMAs, setActiveMAs] = useState<MaPeriod[]>([5, 20]);
  const range = selectedRange?.dates === dates ? selectedRange.range : null;

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const chart = createChart(element, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#111b2b' }, textColor: '#a5b5ca', attributionLogo: true },
      grid: { vertLines: { color: '#1a2a3c' }, horzLines: { color: '#1a2a3c' } },
      timeScale: { borderColor: '#2a3b51', rightOffset: 6, barSpacing: 8, minBarSpacing: 3 },
      rightPriceScale: { borderColor: '#2a3b51', scaleMargins: { top: 0.08, bottom: 0.26 } },
    });
    chartRef.current = chart;
    // Chart coordinates are numeric. HUD values keep the original DTO strings.
    const priceFormat = { type: 'price', precision: 3, minMove: 0.001 } as const;
    const series = chart.addSeries(CandlestickSeries, {
      upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down, priceFormat,
    });
    series.setData(bars.map((bar) => ({
      time: bar.trade_date, open: Number(bar.open), high: Number(bar.high),
      low: Number(bar.low), close: Number(bar.close),
    })));
    const volume = chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
    });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });
    volume.setData(bars.flatMap((bar) => bar.volume === null ? [] : [{
      time: bar.trade_date, value: bar.volume,
      color: Number(bar.close) >= Number(bar.open) ? 'rgba(239, 68, 68, 0.45)' : 'rgba(34, 197, 94, 0.45)',
    }]));
    maSeries.current = maPeriods.map((period, index) => {
      const line = chart.addSeries(LineSeries, {
        color: maColors[period], lineWidth: 1, priceFormat, visible: false,
        lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
      });
      line.setData(averages[index]);
      return line;
    });
    chart.subscribeCrosshairMove(({ time }: MouseEventParams) => setCursor(typeof time === 'string' ? time : null));
    showRange(chart, dates.length, 100);
    return () => {
      chart.remove();
      chartRef.current = null;
      maSeries.current = [];
    };
  }, [bars, dates, averages]);

  useEffect(() => {
    maSeries.current.forEach((line, index) => line.applyOptions({ visible: activeMAs.includes(maPeriods[index]) }));
  }, [activeMAs, dates]);

  function selectRange(value: DateRange) {
    if (chartRef.current) showRange(chartRef.current, dates.length, ranges[value]);
    setSelectedRange({ dates, range: value });
  }

  if (!dates.length) return <p className="empty">暂无可绘制的数据。</p>;
  const hoveredIndex = cursor ? dates.indexOf(cursor) : -1;
  const index = hoveredIndex >= 0 ? hoveredIndex : dates.length - 1;
  const activeBar = bars[index];
  const previousClose = index > 0 ? Number(bars[index - 1]?.close) : 0;
  const dailyChange = activeBar?.pct_chg != null
    ? Number(activeBar.pct_chg) / 100
    : (activeBar && previousClose ? (Number(activeBar.close) - previousClose) / previousClose : null);

  return <figure className="chart candle-chart">
    <figcaption className="chart-legend tabular-nums"><time>{dates[index]}</time>
      <span>开 <DecimalValue raw={activeBar.open} formatted={formatPrice(activeBar.open)} /></span>
      <span>高 <DecimalValue raw={activeBar.high} formatted={formatPrice(activeBar.high)} /></span>
      <span>低 <DecimalValue raw={activeBar.low} formatted={formatPrice(activeBar.low)} /></span>
      <span>收 <DecimalValue raw={activeBar.close} formatted={formatPrice(activeBar.close)} /></span>
      <span>涨跌 <DecimalValue raw={activeBar.pct_chg} formatted={formatPercent(dailyChange)}
        className={Number(dailyChange) > 0 ? 'market-up' : Number(dailyChange) < 0 ? 'market-down' : undefined} /></span>
      <span>量 <DecimalValue raw={activeBar.volume} formatted={formatVolume(activeBar.volume)} /></span>
      {maPeriods.map((period, i) => activeMAs.includes(period) &&
        <span key={period} style={{ color: maColors[period] }}>MA{period} {formatPrice(averages[i][index - period + 1]?.value)}</span>)}
    </figcaption>
    <div className="chart-toolbar">
      <div className="pills" role="group" aria-label="图表范围">{candleRanges.map((value) =>
        <button type="button" key={value} aria-pressed={range === value} onClick={() => selectRange(value)}>{value}</button>)}</div>
      <div className="pills" role="group" aria-label="移动平均线">{maPeriods.map((period) =>
        <button type="button" key={period} aria-pressed={activeMAs.includes(period)} onClick={() => setActiveMAs((current) =>
          current.includes(period) ? current.filter((value) => value !== period) : [...current, period])}>MA{period}</button>)}</div>
    </div>
    <div ref={container} className="chart-canvas tall" aria-label={label} />
  </figure>;
}
