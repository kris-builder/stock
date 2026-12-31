import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Chart, computeMA } from './charts';
import type { DailyBar } from './copilot-contract';
import { formatCurrency, formatDrawdown, formatInteger, formatPercent, formatPrice, formatRatio, formatUsd, formatVolume } from './format';

describe('financial display precision', () => {
  it('formats signed percentages and removes rounded negative zero', () => {
    expect(formatPercent('0.179192')).toBe('+17.92%');
    expect(formatPercent('-0.0517')).toBe('-5.17%');
    expect(formatPercent(0)).toBe('0.00%');
    expect(formatPercent(-0.00001)).toBe('0.00%');
    expect(formatPercent('0.179192', { signed: false, decimals: 1 })).toBe('17.9%');
  });

  it('normalizes live and demo drawdowns to a negative percentage', () => {
    expect(formatDrawdown('0.0517')).toBe('-5.17%');
    expect(formatDrawdown('-0.0115')).toBe('-1.15%');
    expect(formatDrawdown('0.0000')).toBe('0.00%');
    expect(formatDrawdown('0.00001')).toBe('-0.00%');
  });

  it('formats CNY, prices, ratios, integers and micro-costs with their own precision', () => {
    expect(formatCurrency('117919.21')).toBe('¥117,919.21');
    expect(formatCurrency('-843.74')).toBe('-¥843.74');
    expect(formatCurrency('1234.56', { signed: true })).toBe('+¥1,234.56');
    expect(formatPrice('4.63')).toBe('4.630');
    expect(formatRatio('1.3233')).toBe('1.32');
    expect(formatRatio(24.52, 'x')).toBe('24.52x');
    expect(formatInteger('2899.7')).toBe('2,900');
    expect(formatInteger(182, ' 天')).toBe('182 天');
    expect(formatUsd('0.000360')).toBe('$0.0004');
  });

  it('abbreviates local volume units and groups large 万 values', () => {
    expect(formatVolume(2900)).toBe('2,900');
    expect(formatVolume(12456000)).toBe('1,245.6万');
    expect(formatVolume(125000000)).toBe('1.25亿');
    expect(formatVolume(Infinity)).toBe('—');
  });

  it('shows a dash consistently for missing or invalid values', () => {
    for (const format of [formatPercent, formatDrawdown, formatCurrency, formatPrice, formatRatio, formatInteger, formatUsd]) {
      for (const input of [null, undefined, '', 'NaN', NaN, Infinity]) expect(format(input)).toBe('—');
    }
    for (const input of [null, undefined, NaN]) expect(formatVolume(input)).toBe('—');
  });
});

function bar(trade_date: string, close: string): DailyBar {
  return { trade_date, close, open: close, high: close, low: close,
    volume: null, amount: null, pct_chg: null };
}

describe('chart display data', () => {
  it('aligns averages with the last bar of each sorted period', () => {
    const bars = [bar('2025-01-06', '6'), bar('2025-01-02', '2'), bar('2025-01-03', '4')];
    expect(computeMA(bars, 2)).toEqual([{ time: '2025-01-03', value: 3 }, { time: '2025-01-06', value: 5 }]);
    expect(computeMA(bars, 4)).toEqual([]);
    expect(bars[0].trade_date).toBe('2025-01-06');
  });

  it('renders the latest candle HUD, raw prices and the default MA choices', () => {
    const bars = [bar('2025-01-03', '4.6300'), bar('2025-01-02', '4.00')];
    const html = renderToStaticMarkup(createElement(Chart, { data: { kind: 'candles', bars }, label: 'K 线' }));
    expect(html).toContain('title="4.6300"');
    expect(html).toContain('+15.75%');
    expect(html).toContain('aria-pressed="true">MA5');
    expect(html).toContain('aria-pressed="true">MA20');
    expect(html).toContain('aria-pressed="false">MA10');
    bars[0].pct_chg = '1.256';
    const feedHtml = renderToStaticMarkup(createElement(Chart, { data: { kind: 'candles', bars }, label: 'K 线' }));
    expect(feedHtml).toContain('title="1.256"');
    expect(feedHtml).toContain('+1.26%');
  });
});
