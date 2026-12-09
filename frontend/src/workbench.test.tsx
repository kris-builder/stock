import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { createApi, createIdempotencyKeys } from './api';
import { createDemoTransport } from './demo';
import { Diagnostics } from './diagnostics';
import { Promote } from './paper';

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
