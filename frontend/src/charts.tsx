import { useEffect, useMemo, useRef, useState } from 'react';
import { AreaSeries, CandlestickSeries, ColorType, createChart, createSeriesMarkers, HistogramSeries, LineSeries } from 'lightweight-charts';
import type { AutoscaleInfoProvider, IChartApi, ISeriesApi, ISeriesMarkersPluginApi, LogicalRange, MouseEventParams, SeriesMarker, Time } from 'lightweight-charts';
import type { Bar, NavPoint, TradeRecord } from './contract';
import { formatCurrency, formatDrawdown, formatPercent, formatPrice, formatVolume } from './format';
import { DecimalValue } from './ui';

const up = '#ef4444';
const down = '#22c55e';
const maPeriods = [5, 10, 20, 60] as const;
const maColors = { 5: '#f1bd72', 10: '#c4a2ff', 20: '#83aaff', 60: '#59d7b4' };
type MaPeriod = typeof maPeriods[number];

export type MarkerMode = 'filled' | 'all' | 'hidden';
const markerStyles = {
  B: { color: up, shape: 'arrowUp', position: 'belowBar' },
  S: { color: down, shape: 'arrowDown', position: 'aboveBar' },
  R: { color: '#f59e0b', shape: 'circle', position: 'aboveBar' },
} as const;

export function makeMarkers(dates: string[], trades: TradeRecord[], mode: MarkerMode = 'all'): SeriesMarker<Time>[] {
  if (mode === 'hidden') return [];
  const validDates = new Set(dates);
  const byDate = new Map<string, Record<keyof typeof markerStyles, number>>();
  for (const trade of trades) {
    if (!validDates.has(trade.trade_date) || (mode === 'filled' && trade.status !== 'FILLED')) continue;
    const counts = byDate.get(trade.trade_date) ?? { B: 0, S: 0, R: 0 };
    const glyph = trade.status === 'REJECTED' ? 'R' : trade.side === 'BUY' ? 'B' : 'S';
    counts[glyph]++;
    byDate.set(trade.trade_date, counts);
  }
  const markers: SeriesMarker<Time>[] = [];
  for (const time of [...byDate.keys()].sort()) {
    const counts = byDate.get(time)!;
    for (const glyph of ['B', 'S', 'R'] as const) {
      const count = counts[glyph];
      if (count) markers.push({ time, ...markerStyles[glyph], text: count > 1 ? glyph + '×' + count : glyph });
    }
  }
  return markers;
}

function thinMarkerLabels(markers: SeriesMarker<Time>[], dates: string[], spacing: number) {
  const indexes = new Map(dates.map((date, index) => [date, index]));
  const lastLabel = new Map<string, { index: number; width: number }>();
  return markers.map((marker) => {
    const index = indexes.get(String(marker.time))!;
    const width = (marker.text?.length ?? 0) * 8 + 4;
    const previous = lastLabel.get(marker.position);
    if (previous && index !== previous.index && (index - previous.index) * spacing < (width + previous.width) / 2) {
      return { ...marker, text: undefined };
    }
    lastLabel.set(marker.position, { index, width: previous?.index === index ? Math.max(width, previous.width) : width });
    return marker;
  });
}

type CandleBar = Pick<Bar, 'trade_date' | 'open' | 'high' | 'low' | 'close' | 'volume' | 'pct_chg'>;

function sortByDate<T extends { trade_date: string }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
}

export function computeMA(bars: CandleBar[], period: number): Array<{ time: string; value: number }> {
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

export function toUnderwaterPoints(points: NavPoint[]): Array<{ time: string; value: number }> {
  return sortByDate(points).map(({ trade_date, drawdown }) => ({
    time: trade_date, value: Number(drawdown) ? -Math.abs(Number(drawdown)) * 100 : 0,
  }));
}

const ranges = { '1M': 22, '3M': 66, '6M': 132, '1Y': 250, ALL: Infinity };
type DateRange = keyof typeof ranges;
const candleRanges: DateRange[] = ['1M', '3M', '6M', '1Y', 'ALL'];
const navRanges: DateRange[] = ['3M', '6M', '1Y', 'ALL'];
const markerModes = { filled: '仅成交', all: '含拒单', hidden: '隐藏' };
const noTrades: TradeRecord[] = [];
type ChartData = { kind: 'candles'; bars: CandleBar[] } | { kind: 'nav' | 'drawdown'; points: NavPoint[]; benchmark?: string };
type ChartProps = { data: ChartData; trades?: TradeRecord[]; label: string };

function showRange(chart: IChartApi, length: number, count: number, candles: boolean) {
  const scale = chart.timeScale();
  if (candles) {
    const visibleBars = Math.min(length, count) + 6;
    const width = scale.width();
    // Temporarily allow tighter spacing when the selected window needs it.
    if (width > 0) scale.applyOptions({ minBarSpacing: Math.min(3, width / visibleBars) });
  }
  if (length <= count) scale.fitContent();
  else scale.setVisibleLogicalRange({ from: length - count, to: length + 5 });
}

const underwaterAutoscale: AutoscaleInfoProvider = (original) => {
  const info = original();
  if (!info?.priceRange) return info;
  return { ...info, priceRange: { minValue: Math.min(info.priceRange.minValue, -0.01), maxValue: 0 } };
};

export function Chart(props: ChartProps) {
  return <ChartFigure key={props.data.kind} {...props} />;
}

function ChartFigure({ data, trades = noTrades, label }: ChartProps) {
  const { kind } = data;
  const inputBars = data.kind === 'candles' ? data.bars : null;
  const inputPoints = data.kind !== 'candles' ? data.points : null;
  const bars = useMemo(() => inputBars ? sortByDate(inputBars) : [], [inputBars]);
  const points = useMemo(() => inputPoints ? sortByDate(inputPoints) : [], [inputPoints]);
  const dates = useMemo(() => (kind === 'candles' ? bars : points).map((row) => row.trade_date), [kind, bars, points]);
  const averages = useMemo(() => maPeriods.map((period) => computeMA(bars, period)), [bars]);
  const container = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const markerPlugin = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const maSeries = useRef<ISeriesApi<'Line'>[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [selectedRange, setSelectedRange] = useState<{ dates: string[]; range: DateRange } | null>(null);
  const [markerMode, setMarkerMode] = useState<MarkerMode | null>(null);
  const [activeMAs, setActiveMAs] = useState<MaPeriod[]>([5, 20]);
  const mode = markerMode ?? (kind === 'nav' && trades.length > 30 ? 'hidden' : 'filled');
  const range = selectedRange?.dates === dates ? selectedRange.range : null;

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const chart = createChart(element, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#111b2b' }, textColor: '#a5b5ca', attributionLogo: true },
      grid: { vertLines: { color: '#1a2a3c' }, horzLines: { color: '#1a2a3c' } },
      timeScale: { borderColor: '#2a3b51', ...(kind === 'candles' && { rightOffset: 6, barSpacing: 8, minBarSpacing: 3 }) },
      rightPriceScale: {
        borderColor: '#2a3b51',
        ...(kind === 'candles' && { scaleMargins: { top: 0.08, bottom: 0.26 } }),
        ...(kind === 'drawdown' && { scaleMargins: { top: 0, bottom: 0.12 } }),
      },
    });
    chartRef.current = chart;
    // Chart coordinates are numeric. HUD values keep the original DTO strings.
    if (kind === 'candles') {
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
      markerPlugin.current = createSeriesMarkers(series);
    } else if (kind === 'nav') {
      const priceFormat = { type: 'custom', formatter: (value: number) => formatCurrency(value) } as const;
      const equity = chart.addSeries(LineSeries, { color: '#59d7b4', lineWidth: 2, priceLineVisible: false, priceFormat });
      equity.setData(points.map((point) => ({ time: point.trade_date, value: Number(point.equity) })));
      const benchmark = chart.addSeries(LineSeries, { color: '#83aaff', lineWidth: 2, priceLineVisible: false, priceFormat });
      benchmark.setData(points.map((point) => ({ time: point.trade_date, value: Number(point.benchmark_equity) })));
      markerPlugin.current = createSeriesMarkers(equity);
    } else {
      const drawdown = chart.addSeries(AreaSeries, {
        invertFilledArea: true, lineColor: up, topColor: 'rgba(239, 68, 68, 0.09)',
        bottomColor: 'rgba(239, 68, 68, 0.32)', lineWidth: 2, priceLineVisible: false,
        priceFormat: { type: 'custom', formatter: (v: number) => v.toFixed(2) + '%' },
        autoscaleInfoProvider: underwaterAutoscale,
      });
      drawdown.setData(toUnderwaterPoints(points));
    }
    chart.subscribeCrosshairMove(({ time }: MouseEventParams) => setCursor(typeof time === 'string' ? time : null));
    showRange(chart, dates.length, kind === 'candles' ? 100 : Infinity, kind === 'candles');
    return () => {
      chart.remove();
      chartRef.current = null;
      markerPlugin.current = null;
      maSeries.current = [];
    };
  }, [kind, bars, points, dates, averages]);

  useEffect(() => {
    const plugin = markerPlugin.current;
    const scale = chartRef.current?.timeScale();
    if (!plugin || !scale) return;
    const markers = makeMarkers(dates, trades, mode);
    if (markers.length === 0) {
      plugin.setMarkers([]);
      return;
    }
    let previousSpacing = -1;
    const refreshMarkers = (range: LogicalRange | null) => {
      const spacing = range ? Math.min(64, Math.floor(scale.width() / (range.to - range.from + 1))) : 64;
      if (spacing === previousSpacing) return;
      previousSpacing = spacing;
      plugin.setMarkers(thinMarkerLabels(markers, dates, spacing));
    };
    refreshMarkers(scale.getVisibleLogicalRange());
    scale.subscribeVisibleLogicalRangeChange(refreshMarkers);
    return () => scale.unsubscribeVisibleLogicalRangeChange(refreshMarkers);
  }, [dates, trades, mode]);

  useEffect(() => {
    maSeries.current.forEach((line, index) => line.applyOptions({ visible: activeMAs.includes(maPeriods[index]) }));
  }, [activeMAs, dates]);

  function selectRange(value: DateRange) {
    if (chartRef.current) showRange(chartRef.current, dates.length, ranges[value], kind === 'candles');
    setSelectedRange({ dates, range: value });
  }

  if (!dates.length) return <p className="empty">暂无可绘制的数据。</p>;
  const hoveredIndex = cursor ? dates.indexOf(cursor) : -1;
  const index = hoveredIndex >= 0 ? hoveredIndex : dates.length - 1;
  const activeBar = bars[index];
  const activePoint = points[index];
  const previousClose = index > 0 ? Number(bars[index - 1]?.close) : 0;
  const dailyChange = activeBar?.pct_chg != null
    ? Number(activeBar.pct_chg) / 100
    : (activeBar && previousClose ? (Number(activeBar.close) - previousClose) / previousClose : null);
  const availableRanges = kind === 'candles' ? candleRanges : kind === 'nav' && dates.length > 66 ? navRanges : [];
  const showMarkers = kind !== 'drawdown' && trades.length > 0;

  return <figure className={'chart' + (kind === 'candles' ? ' candle-chart' : '')}>
    <figcaption className="chart-legend tabular-nums"><time>{dates[index]}</time>
      {activeBar && <>
        <span>开 <DecimalValue raw={activeBar.open} formatted={formatPrice(activeBar.open)} /></span>
        <span>高 <DecimalValue raw={activeBar.high} formatted={formatPrice(activeBar.high)} /></span>
        <span>低 <DecimalValue raw={activeBar.low} formatted={formatPrice(activeBar.low)} /></span>
        <span>收 <DecimalValue raw={activeBar.close} formatted={formatPrice(activeBar.close)} /></span>
        <span>涨跌 <DecimalValue raw={activeBar.pct_chg} formatted={formatPercent(dailyChange)}
          className={Number(dailyChange) > 0 ? 'market-up' : Number(dailyChange) < 0 ? 'market-down' : undefined} /></span>
        <span>量 <DecimalValue raw={activeBar.volume} formatted={formatVolume(activeBar.volume)} /></span>
        {maPeriods.map((period, i) => activeMAs.includes(period) &&
          <span key={period} style={{ color: maColors[period] }}>MA{period} {formatPrice(averages[i][index - period + 1]?.value)}</span>)}
      </>}
      {activePoint && (kind === 'drawdown'
        ? <span>回撤 <DecimalValue raw={activePoint.drawdown} formatted={formatDrawdown(activePoint.drawdown)} className="negative" /></span>
        : <><span>权益 <DecimalValue raw={activePoint.equity} formatted={formatCurrency(activePoint.equity)} className="positive" /></span>
          <span>{data.kind === 'nav' && data.benchmark ? data.benchmark + ' 基准' : '基准'} <DecimalValue
            raw={activePoint.benchmark_equity} formatted={formatCurrency(activePoint.benchmark_equity)} className="benchmark" /></span></>)}
    </figcaption>
    {(availableRanges.length > 0 || showMarkers) && <div className="chart-toolbar">
      {availableRanges.length > 0 && <div className="pills" role="group" aria-label="图表范围">{availableRanges.map((value) =>
        <button type="button" key={value} aria-pressed={range === value} onClick={() => selectRange(value)}>{value}</button>)}</div>}
      {kind === 'candles' && <div className="pills" role="group" aria-label="移动平均线">{maPeriods.map((period) =>
        <button type="button" key={period} aria-pressed={activeMAs.includes(period)} onClick={() => setActiveMAs((current) =>
          current.includes(period) ? current.filter((value) => value !== period) : [...current, period])}>MA{period}</button>)}</div>}
      {showMarkers && <div className="pills" role="group" aria-label="交易标记">{(Object.keys(markerModes) as MarkerMode[]).map((value) =>
        <button type="button" key={value} aria-pressed={mode === value} onClick={() => setMarkerMode(value)}>{markerModes[value]}</button>)}</div>}
    </div>}
    <div ref={container} className={'chart-canvas' + (kind === 'drawdown' ? ' short' : kind === 'candles' ? ' tall' : '')} aria-label={label} />
  </figure>;
}
