import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { createApi, createIdempotencyKeys } from './api';
import { createDemoTransport } from './demo';
import { Diagnostics } from './diagnostics';
import { Promote } from './paper';

describe('workbench report markup', () => {
  it('renders raw decimal values and the OOS benchmark, risk and robustness sections', async () => {
    const api = createApi(createDemoTransport());
    const { data: strategy } = await api.strategy('demo-momentum');
    const report = strategy.latest_report!;
    const html = renderToStaticMarkup(<Diagnostics api={api} strategy={strategy} report={report} />);
    expect(html).toContain('0.10846');
    expect(html).toContain('510300.SH 基准年化收益');
    expect(html).toContain('0.0660');
    expect(html).toContain('多重检验风险');
    expect(html).toContain('T_PLUS_1_FROZEN');
    expect(html).toContain('参数稳健性 ±10%');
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
});
