import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { createApi, createIdempotencyKeys } from './api';
import type { AttributionReview, LatestOverlayResponse } from './contract';
import { createDemoTransport } from './demo';
import { Diagnostics } from './diagnostics';
import { AnomalyRadar } from './market';
import { AttributionReviewCard, Promote } from './paper';
import { FactorCatalog, MemoryPool } from './research';
import { RiskOverlayCard } from './risk';

describe('workbench report markup', () => {
  it('formats report metrics, preserves raw decimals and summarizes the promotion gate', async () => {
    const api = createApi(createDemoTransport());
    const { data: strategy } = await api.strategy('demo-momentum');
    const report = strategy.latest_report!;
    const html = renderToStaticMarkup(<Diagnostics api={api} strategy={strategy} report={report} />);
    expect(html).toContain('+10.85%');
    expect(html).toContain('-1.15%');
    expect(html).toContain('title="0.10846"');
    expect(html).toContain('510300.SH 基准年化收益');
    expect(html).toContain('+6.60%');
    expect(html).toContain('title="0.0660"');
    expect(html).toContain('多重检验风险');
    expect(html).toContain('T_PLUS_1_FROZEN');
    expect(html).toContain('参数稳健性 ±10%');
    expect(html).toContain('5.56%');
    expect(html).toContain('策略诊断摘要');
    expect(html).toContain('已通过样本外门禁，可直接点击上方「上架模拟盘」');
  });

  it('disables promotion for failed reports and explains the reason', async () => {
    const api = createApi(createDemoTransport());
    const keys = createIdempotencyKeys();
    const { data: failed } = await api.strategy('demo-reversal');
    const { data: verified } = await api.strategy('demo-momentum');
    const markup = (strategy: typeof failed) => renderToStaticMarkup(
      <Promote api={api} keys={keys} strategy={strategy} onPromoted={() => undefined} />,
    );
    expect(markup(failed)).toContain('<fieldset disabled=""');
    expect(markup(failed)).toContain('GATE_NOT_PASSED');
    expect(markup(failed)).toContain(failed.latest_report?.gate?.reasons[0]);
    expect(markup(verified)).not.toContain('disabled=""');
  });

  it('keeps promotion and the summary in sync for the newest version in a descending list', async () => {
    const api = createApi(createDemoTransport());
    const keys = createIdempotencyKeys();
    const { data: strategy } = await api.strategy('demo-momentum');
    const original = strategy.versions[0];
    const newest = { ...original, version_id: 'version-2', version_no: 2 };
    const versions = [newest, original];
    const render = (versionId: string) => {
      const report = { ...strategy.latest_report!, version_id: versionId };
      const current = { ...strategy, versions, latest_report: report };
      return renderToStaticMarkup(<>
        <Promote api={api} keys={keys} strategy={current} onPromoted={() => undefined} />
        <Diagnostics api={api} strategy={current} report={report} />
      </>);
    };
    expect(render(original.version_id)).toContain('<fieldset disabled=""');
    expect(render(original.version_id)).not.toContain('可直接点击上方');
    expect(render(newest.version_id)).not.toContain('<fieldset disabled=""');
    expect(render(newest.version_id)).toContain('可直接点击上方');
  });
});

describe('Phase 2 workbench markup', () => {
  const api = createApi(createDemoTransport());
  const onResearch = () => undefined;

  function expectDecimal(html: string, raw: string, formatted: string) {
    expect(html).toContain('title="' + raw + '"');
    expect(html).toContain('>' + formatted + '</span>');
    expect(html).not.toContain('>' + raw + '<');
  }

  it('shows the factor family, formula and minimum warmup in the catalog', async () => {
    const { data } = await api.factorsCatalog('rolling');
    const html = renderToStaticMarkup(<FactorCatalog items={data.items} />);
    expect(html).toContain('ROC_20');
    expect(html).toContain('rolling');
    expect(html).toContain('close / shift(close, 20) - 1');
    expectDecimal(html, '21', '21 日');
    expect(html).not.toContain('KMID');
  });

  it('shows reusable research knowledge, the SOTA badge and formatted OOS metrics', async () => {
    const { data } = await api.researchMemory();
    const html = renderToStaticMarkup(<MemoryPool items={data.items} onPromptChange={onResearch} />);
    expect(html).toContain(data.items[0].concise_knowledge);
    expect(html).toContain('SOTA');
    expect(html).toContain('参考此经验');
    expectDecimal(html, '1.321901', '1.32');
    expectDecimal(html, '0.051719', '-5.17%');
  });

  it('shows placeholders for research memory without a strategy version or evaluation metrics', async () => {
    const { data } = await api.researchMemory();
    const memory = {
      ...data.items[0], strategy_id: null, version_id: null,
      metrics_vector: {
        oos_sharpe: null, oos_annualized_return: null, oos_excess_return: null, max_drawdown: null,
        win_rate: null, turnover: null, robustness_passed: null, gate_passed: false,
      },
    };
    const html = renderToStaticMarkup(<MemoryPool items={[memory]} onPromptChange={onResearch} />);
    expect(html).toContain(memory.concise_knowledge);
    expect(html.match(/class="tabular-nums">—<\/span>/g)).toHaveLength(2);
  });

  it('labels all anomaly categories and distinguishes ratios from percentage thresholds', async () => {
    const { data } = await api.marketAnomalies();
    const html = renderToStaticMarkup(<AnomalyRadar data={data} onResearch={onResearch} />);
    for (const label of ['PRICE_SPIKE', 'PRICE_DROP', 'VOLUME_SURGE', 'DRAWDOWN_ALERT']) expect(html).toContain(label);
    expect(html).toContain('高风险');
    expect(html).toContain('用此线索发起研发');
    expect(html).toContain('<strong>组合账户</strong>');
    expect(html).toContain('aria-label="组合账户 回撤预警：用此线索发起研发"');
    expectDecimal(html, '2.153901', '2.15x');
    expectDecimal(html, '1.8', '1.80x');
    expectDecimal(html, '-0.047381', '-4.74%');
    expectDecimal(html, '0.123579', '-12.36%');
  });

  it('renders overlay weights and expandable, dated risk evidence with safe source links', () => {
    const result: LatestOverlayResponse = {
      overlay: { overlay_id: 'ov-1', debate_id: 'd-1', as_of_date: '2026-09-24', exposure_scale: '0.600123',
        symbol_caps: { '510300.SH': '0.250041' }, rationale: '降低整体敞口。', evidence_ids: ['ev-1', 'ev-2'],
        created_at: '2026-09-24T08:00:00Z', expires_at: '2026-09-25T08:00:00Z' },
      evidence: [
        { evidence_id: 'ev-1', title: '宽基 ETF 波动提示', summary: '成交额放大且波动抬升。', source: 'exchange_notice',
          published_at: '2026-09-24T07:00:00Z', symbols: ['510300.SH'], url: 'https://example.invalid/notice', content_hash: 'hash' },
        { evidence_id: 'ev-2', title: '行情摘要', summary: '日线波动走高。', source: 'market_bars',
          published_at: '2026-09-24T07:30:00Z', symbols: [], url: 'file:///notice', content_hash: 'another-hash' },
      ],
    };
    const html = renderToStaticMarkup(<RiskOverlayCard result={result} />);
    expectDecimal(html, '0.600123', '60.01%');
    expectDecimal(html, '0.250041', '25.00%');
    expect(html).toContain('降低整体敞口。');
    expect(html).toContain('<details');
    expect(html).toContain('宽基 ETF 波动提示');
    expect(html).toContain('成交额放大且波动抬升。');
    expect(html).toContain('exchange_notice');
    expect(html).toContain('<time dateTime="2026-09-24T07:00:00Z"');
    expect(html).toContain('href="https://example.invalid/notice"');
    expect(html).not.toContain('file:///notice');
  });

  it('renders contributors, detractors, costs, overlay status and a review prompt', () => {
    const review: AttributionReview = {
      review_id: 'rev-1', portfolio_id: 'p-1', trade_date: '2026-09-24', headline: '黄金 ETF 贡献主要收益',
      summary: '组合当日缩减了整体敞口。', top_contributors: [{ symbol: '518880.SH', pnl: '1268.204712' }],
      top_detractors: [{ symbol: '510500.SH', pnl: '-120.504712' }], commission_total: '10.000012',
      slippage_total: '4.201123', overlay_applied: true, suggested_prompts: ['评估黄金 ETF 权重上限'],
      created_at: '2026-09-24T08:00:00Z',
    };
    const html = renderToStaticMarkup(<AttributionReviewCard review={review} onResearch={onResearch} />);
    expect(html).toContain(review.headline);
    expect(html).toContain(review.summary);
    expect(html).toContain('已应用风控叠加');
    expect(html).toContain(review.suggested_prompts[0]);
    expectDecimal(html, '1268.204712', '+¥1,268.20');
    expectDecimal(html, '-120.504712', '-¥120.50');
    expectDecimal(html, '10.000012', '¥10.00');
    expectDecimal(html, '4.201123', '¥4.20');
  });
});
