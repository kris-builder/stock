import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { createApi, createIdempotencyKeys } from './api';
import { Chart, computeMA, makeMarkers, toUnderwaterPoints } from './charts';
import type { Bar, NavPoint, TradeRecord } from './contract';
import { createDemoTransport } from './demo';
import { Diagnostics, paginateTrades, TradeTable } from './diagnostics';
import { formatCurrency, formatDrawdown, formatInteger, formatPercent, formatPrice, formatRatio, formatUsd, formatVolume } from './format';
import { Market } from './market';
import { AccountSummary } from './paper';
import { buildPromptSuggestions, Research } from './research';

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

function bar(trade_date: string, close: string): Bar {
  return { trade_date, close, open: close, high: close, low: close,
    volume: null, amount: null, pct_chg: null, upper_limit: null, lower_limit: null, is_suspended: false };
}

function nav(trade_date: string, drawdown: string): NavPoint {
  return { trade_date, drawdown, equity: '10000', benchmark_equity: '10000' };
}

const buy: TradeRecord = {
  order_id: 'order-0', trade_date: '2025-01-02', symbol: '510300.SH', side: 'BUY', status: 'FILLED',
  requested_qty: 2900, filled_qty: 2900, price: '4.63', commission: '5.00', slippage: '0.13', reject_reason: null,
};
const rejection: TradeRecord = { ...buy, order_id: 'rejected-0', status: 'REJECTED', filled_qty: 0, reject_reason: 'LIMIT_UP_BUY_REJECTED' };

describe('chart display data', () => {
  it('aligns averages with the last bar of each sorted period', () => {
    const bars = [bar('2025-01-06', '6'), bar('2025-01-02', '2'), bar('2025-01-03', '4')];
    expect(computeMA(bars, 2)).toEqual([{ time: '2025-01-03', value: 3 }, { time: '2025-01-06', value: 5 }]);
    expect(computeMA(bars, 4)).toEqual([]);
    expect(bars[0].trade_date).toBe('2025-01-06');
  });

  it('plots both drawdown conventions as sorted non-positive percentages', () => {
    const points = toUnderwaterPoints([nav('2025-01-06', '-0.0115'), nav('2025-01-02', '0.0000'), nav('2025-01-03', '0.0517')]);
    expect(points.map(({ time }) => time)).toEqual(['2025-01-02', '2025-01-03', '2025-01-06']);
    expect(points[0].value).toBe(0);
    expect(points[1].value).toBeCloseTo(-5.17);
    expect(points[2].value).toBeCloseTo(-1.15);
    expect(points.every(({ value }) => value <= 0)).toBe(true);
  });

  it('filters and aggregates same-day marker types and skips dates without data', () => {
    const sell: TradeRecord = { ...buy, side: 'SELL', order_id: 'sell-0' };
    const trades = [buy, { ...buy, order_id: 'order-1' }, sell, rejection, { ...rejection, order_id: 'rejected-1', side: 'SELL' as const },
      { ...buy, trade_date: '2025-01-01' }];
    const dates = ['2025-01-02'];
    expect(makeMarkers(dates, trades, 'hidden')).toEqual([]);
    expect(makeMarkers(dates, trades, 'filled').map(({ text }) => text)).toEqual(['B×2', 'S']);
    expect(makeMarkers(dates, trades, 'all')).toEqual([
      { time: dates[0], text: 'B×2', color: '#ef4444', shape: 'arrowUp', position: 'belowBar' },
      { time: dates[0], text: 'S', color: '#22c55e', shape: 'arrowDown', position: 'aboveBar' },
      { time: dates[0], text: 'R×2', color: '#f59e0b', shape: 'circle', position: 'aboveBar' },
    ]);
  });

  it('renders the latest candle HUD, raw prices and the default MA choices', () => {
    const bars = [bar('2025-01-03', '4.6300'), bar('2025-01-02', '4.00')];
    const html = renderToStaticMarkup(createElement(Chart, { data: { kind: 'candles', bars }, trades: [buy], label: 'K 线' }));
    expect(html).toContain('title="4.6300"');
    expect(html).toContain('+15.75%');
    expect(html).toContain('aria-pressed="true">MA5');
    expect(html).toContain('aria-pressed="true">MA20');
    expect(html).toContain('aria-pressed="false">MA10');
    expect(html).toContain('aria-pressed="true">仅成交');
    bars[0].pct_chg = '1.256';
    const feedHtml = renderToStaticMarkup(createElement(Chart, { data: { kind: 'candles', bars }, label: 'K 线' }));
    expect(feedHtml).toContain('title="1.256"');
    expect(feedHtml).toContain('+1.26%');
  });
});

describe('workbench summary and research UX', () => {
  it('renders 25 trades on the first page, offers sorted symbols and filters across pages', () => {
    const trades = Array.from({ length: 30 }, (_, i) => ({
      ...(i >= 25 ? rejection : buy), order_id: 'test-order-' + i, symbol: i % 2 ? '510300.SH' : '518880.SH',
    }));
    const html = renderToStaticMarkup(createElement(TradeTable, { trades }));
    expect(html.match(/<td>test-order-/g)).toHaveLength(25);
    expect(html).toContain('第 1 / 2 页 · 共 30 条');
    expect(html).toContain('上一页');
    expect(html).toContain('下一页');
    expect(html).toMatch(/全部标的.*510300\.SH.*518880\.SH/);
    expect(paginateTrades(trades, '', '', 2).rows).toHaveLength(5);
    const filtered = paginateTrades(trades, '510300.SH', 'REJECTED', 1);
    expect(filtered.rows.map(({ order_id }) => order_id)).toEqual(['test-order-25', 'test-order-27', 'test-order-29']);
    expect(filtered).toMatchObject({ total: 3, pages: 1, currentPage: 1 });
  });

  it('summarizes failed gates and preserves the exact drawdown value', async () => {
    const api = createApi(createDemoTransport());
    const { data: strategy } = await api.strategy('demo-reversal');
    const report = strategy.latest_report!;
    const html = renderToStaticMarkup(createElement(Diagnostics, { api, strategy, report }));
    expect(html).toContain('门禁未通过');
    expect(html).toContain('参数稳健性未通过');
    expect(html).toContain(report.gate?.reasons[0]);
    expect(html).toContain('title="-0.0115"');
    expect(html).toContain('未超过 15% 上限');
  });

  it('shows settlement and T+1 in the account summary', () => {
    const html = renderToStaticMarkup(createElement(AccountSummary, {
      dashboard: {
        portfolio_id: 'p1', strategy_id: 's1', version_id: 'v1', status: 'PAPER_ACTIVE',
        cash: '95689.8100', total_equity: '99974.8100', total_return: '-0.0003', max_drawdown: '0.0003',
        orders: [], monthly_returns: [], nav_curve: [nav('2025-01-03', '0.0003')],
        positions: [{ symbol: '510300.SH', total_qty: 1000, frozen_qty: 1000, available_qty: 0, avg_cost: '4.285',
          last_price: '4.285', market_value: '4285.00', unrealized_pnl: '0.00' }],
      },
      lastTradeDate: '2025-01-02',
    }));
    expect(html).toContain('2025-01-03');
    expect(html).toContain('¥99,974.81');
    expect(html).toContain('title="99974.8100"');
    expect(html).toContain('T+1 冻结份额');
  });

  it('renders four suggestions informed by the strategy list and keeps the prefilled prompt', async () => {
    const api = createApi(createDemoTransport());
    const { data: { items } } = await api.strategies();
    const failed = items.find((item) => item.status === 'GATE_FAILED')!;
    const strategies = [{ ...failed, universe: ['510500.SH'] }];
    const suggestions = buildPromptSuggestions(strategies, true);
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain(failed.name);
    expect(suggestions[1]).toContain('中证 500 ETF');
    expect(buildPromptSuggestions([], true)).not.toEqual(buildPromptSuggestions([], false));
    const prompt = '验证沪深 300 ETF 的动量轮动策略，并检查不同市况下的表现。';
    const html = renderToStaticMarkup(createElement(Research, {
      api, strategies, demo: true, prompt, onPromptChange: () => undefined, onComplete: () => undefined,
    }));
    for (const suggestion of suggestions) expect(html).toContain(suggestion);
    expect(html).toContain(prompt);
  });

  it('prefills the market date range for live and demo sessions', () => {
    const api = createApi(createDemoTransport());
    const keys = createIdempotencyKeys();
    const onResearch = () => undefined;
    const live = renderToStaticMarkup(createElement(Market, { api, keys, demo: false, onResearch }));
    const demo = renderToStaticMarkup(createElement(Market, { api, keys, demo: true, onResearch }));
    for (const date of ['2024-01-01', '2025-12-31']) expect(live).toContain('value="' + date + '"');
    for (const date of ['2026-09-01', '2026-09-24']) expect(demo).toContain('value="' + date + '"');
  });
});
