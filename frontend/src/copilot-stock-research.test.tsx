// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createCopilotApi } from './copilot-api';
import { label, type CompareResult, type Report } from './copilot-research-model';
import { Workbench } from './copilot-workbench';

const stock = { symbol: '300750.SZ', name: '宁德时代', asset_type: 'stock' };
const etf = { ...stock, symbol: '159915.SZ', name: '创业板', asset_type: 'etf' };
const as_of = '2025-04-16T07:00:00.123456Z';

const task = {
  task_id: 'a',
  symbol: stock.symbol,
  status: 'running',
  stage: 'gather',
  remaining_questions: ['现金流'],
  steps: [],
  remaining: { steps: 2, duration_seconds: 120 },
  supplement_version: 0,
};

const cell = {
  period: 2024,
  table: '合并现金流量表',
  row: '经营现金流',
  unit: '千元',
  columns: ['2024年度', '2023年度'],
  current: '100',
  prior: '90',
};

const refWithCell = {
  evidence_id: 'e1',
  source_url: 'javascript:alert(1)',
  title: '<img onerror=alert(1)>',
  page_number: 123,
  document_id: 'd1',
  cell,
};

const refDocOnly = {
  evidence_id: 'e2',
  source_url: 'https://example.invalid/annual.pdf',
  title: '2024年年度报告全文',
  page_number: 45,
  document_id: 'd2',
  cell: null,
};

const report: Report = {
  id: 'r',
  symbol: stock.symbol,
  created_at: as_of,
  as_of,
  summary: '核心摘要：营收稳健，现金流匹配度良好。',
  markdown_report: '## 关键判断\n\n**经营现金流**持续改善。\n\n| 指标 | 数值 |\n| --- | --- |\n| 现金流 | 100千元 |',
  delivery_status: 'complete',
  stop_reason: 'sufficient_evidence',
  key_findings: [{ fact: '原表现金流 100 千元', evidence_id: 'e1' }],
  questions: [{ question: '现金流', status: 'answered' }],
  gaps: ['海外产能释放节奏待跟踪'],
  evidence_refs: [refWithCell, refDocOnly],
};

const comparePayload: CompareResult = {
  has_previous: true,
  current_report_id: 'r',
  previous_report_id: 'r-prev',
  symbol: stock.symbol,
  comparison_summary: '较上一版新增 2024 年报现金流核验，核心判断由谨慎转为中性偏积极。',
  conclusion_changes: ['现金流质量确认改善'],
  metric_changes: ['经营现金流由 90 千元增至 100 千元'],
  new_sources: [{ title: '2024年报', source_url: 'https://example.invalid/2024', published_at: as_of }],
  mode: 'llm',
};

let host: HTMLDivElement;
let root: Root;
const writes: { path: string; body: Record<string, unknown>; key: string | null }[] = [];
let paths: string[] = [];

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.useFakeTimers();
  sessionStorage.clear();
  paths = [];
  writes.length = 0;
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  history.replaceState(null, '', '/');
  vi.restoreAllMocks();
  vi.useRealTimers();
  expect(paths).not.toContain('/chat/stream');
});

const error = (code: string, status = 409, details = {}) =>
  Response.json({ error: { code, message: code, details } }, { status });

async function mount(query = '', respond: (path: string) => unknown = () => undefined) {
  history.replaceState(null, '', '/' + query);
  const api = createCopilotApi(async (url, init) => {
    const path = url.replace('/api/copilot', '');
    paths.push(path);
    if (init?.body) {
      writes.push({
        path,
        body: JSON.parse(String(init.body)),
        key: new Headers(init.headers).get('Idempotency-Key'),
      });
    }
    const data =
      (await respond(path)) ??
      (path.startsWith('/brief')
        ? { generated_at: as_of, watchlist_count: 0, items: [], prompt_chips: [] }
        : path === '/research/start'
          ? { task_id: 'a', status: 'pending', reused: false }
          : path === '/research/tasks/a'
            ? task
            : path === '/research/reports/r'
              ? report
              : path === '/research/reports/r/compare'
                ? comparePayload
                : path.startsWith('/symbols')
                  ? { items: [stock, etf] }
                  : { items: [] });
    return data instanceof Response ? data : Response.json(data);
  });
  await act(async () => root.render(<Workbench api={api} />));
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

const buttons = (name: string) =>
  [...host.querySelectorAll('button')].filter(
    (b) => !b.closest('[hidden]') && b.textContent?.trim() === name,
  );

async function click(name: string) {
  const b = buttons(name)[0];
  expect(b, name).toBeDefined();
  await act(async () => {
    b.click();
  });
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

async function input(name: string, value: string) {
  const el = host.querySelector<HTMLInputElement | HTMLTextAreaElement>('[aria-label="' + name + '"]')!;
  expect(el, name).toBeTruthy();
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

const refresh = () =>
  act(async () => {
    window.dispatchEvent(new Event('online'));
  });

it('一键直跑：支持候选消歧、档位切换、默认不勾公开网页并直达任务页', async () => {
  await mount('', (p) =>
    p === '/research/start' && writes.length === 1
      ? error('AMBIGUOUS_SYMBOL', 409, { candidates: [stock, etf] })
      : undefined,
  );
  await click('直接研究个股');
  await input('证券代码或名称', '宁德');
  await advance(180);
  expect(paths.some((p) => p.includes('limit=10'))).toBe(true);
  await input('研究问题', '核查2024年现金流质量');
  await click('深度（deep · 6 步 / 约 7 分钟）');
  await click('一键开始研究');
  expect(host.textContent).toContain('多个标的');
  await click('宁德时代 300750.SZ · A 股');
  expect(host.textContent).toContain('已选 宁德时代 300750.SZ');
  await click('一键开始研究');
  expect(writes[1].path).toBe('/research/start');
  expect(writes[1].body).toMatchObject({
    symbol: '300750.SZ',
    depth: 'deep',
    objective: '核查2024年现金流质量',
    questions: ['核查2024年现金流质量'],
  });
  expect(writes[1].body.scope).toEqual(expect.arrayContaining(['search_announcements']));
  expect(writes[1].body.scope).not.toContain('public_web_search');
  expect(location.search).toContain('task=a');
});

it('自选快捷入口预填标的且 ETF 按钮禁用', async () => {
  await mount('', (p) =>
    p === '/watchlist'
      ? {
          as_of,
          items: [stock, etf].map((x) => ({
            ...x,
            id: x.symbol,
            cache_status: 'empty',
            latest_close: null,
            pct_chg: null,
          })),
        }
      : undefined,
  );
  await click('我的自选与持仓');
  expect(buttons('首版仅支持 A 股个股研究')[0].disabled).toBe(true);
  await click('深度研究');
  expect(host.textContent).toContain('已选 宁德时代 300750.SZ');
});

it('方案 B 研报：渲染 Markdown、任意 document_id 均可下载 PDF、AI 对比与回主对话', async () => {
  await mount('?report=r', (p) =>
    p.endsWith('/documents/d2')
      ? error('missing', 404)
      : p.startsWith('/research/reports?symbol=')
        ? { items: [report, { ...report, id: 'r-prev', summary: '旧版摘要' }] }
        : undefined,
  );
  expect(host.querySelector('.cp-markdown strong')?.textContent).toBe('经营现金流');
  expect(host.querySelector('.cp-markdown table')).toBeTruthy();
  expect(host.querySelector('img,a[href^="javascript:"]')).toBeNull();
  // Both e1 (with cell) and e2 (without cell, only document_id) show PDF download buttons!
  expect(buttons('下载归档 PDF 原件')).toHaveLength(2);
  await act(async () => {
    buttons('下载归档 PDF 原件')[1].click();
  });
  expect(host.textContent).toContain('归档原件不可用');
  expect(host.textContent).toContain(refDocOnly.title);

  // On-demand AI comparison
  await click('让 AI 对比上一版变化');
  expect(writes.some((w) => w.path === '/research/reports/r/compare')).toBe(true);
  expect(host.textContent).toContain(comparePayload.comparison_summary);
  expect(host.textContent).toContain('现金流质量确认改善');
  expect(host.textContent).toContain('旧版摘要');

  // Jump back to main chat with report context
  await click('带本报告回主对话继续聊');
  const composer = host.querySelector<HTMLTextAreaElement>('#copilot-question')!;
  expect(composer.value).toContain('300750.SZ');
  expect(composer.value).toContain('核心摘要');
});

it('无 markdown_report 的旧报告优雅降级不白屏', async () => {
  await mount('?report=r', (p) =>
    p === '/research/reports/r' ? { ...report, markdown_report: '' } : undefined,
  );
  expect(host.textContent).toContain('原表现金流 100 千元');
  expect(host.textContent).toContain('核心摘要');
});

it('错误码大小写归一化（TIMEOUT -> 执行超时）与可恢复重试', async () => {
  expect(label('TIMEOUT')).toBe('执行超时');
  expect(label('DAILY_LIMIT_EXCEEDED')).toContain('上限');
  await mount('?task=a', (p) =>
    p.endsWith('/tasks/a')
      ? { ...task, status: 'failed', error_code: 'TIMEOUT' }
      : p.endsWith('/retry')
        ? { task_id: 'b' }
        : undefined,
  );
  expect(host.textContent).toContain('执行超时');
  await click('重试任务');
  expect(location.search).toContain('task=b');
});

it('无活跃任务时零空转轮询', async () => {
  await mount('');
  const initialCount = paths.length;
  await advance(65000);
  expect(paths.length).toBe(initialCount);
});

it('补充超时直接按任务 ID 对账，不再拉最近 20 条漏捞', async () => {
  await mount('?task=a', (p) => {
    if (p.endsWith('/supplements')) throw new Error('network');
    if (p === '/research/tasks/a' && writes.length > 0) {
      return { ...task, supplements: ['补查海外'], supplement_version: 1 };
    }
    return undefined;
  });
  await input('补充要求', '补查海外');
  await click('提交补充');
  expect(host.textContent).toContain('补充已入队');
  expect(paths.some((p) => p.includes('tasks?'))).toBe(false);
});

it.each(['cancelled', 'succeeded'])('停止与终态竞争 %s 并立即停表', async (status) => {
  let state: Record<string, unknown> = task;
  await mount('?task=a', (p) => {
    if (p.endsWith('/cancel')) {
      state = { ...task, cancel_requested_at: as_of };
      return state;
    }
    if (p.endsWith('/tasks/a')) return state;
  });
  await click('停止研究');
  expect(host.textContent).toContain('正在安全停止');
  state = { ...task, status, report_id: status === 'succeeded' ? 'r' : undefined };
  await advance(2100);
  expect(host.textContent).toContain(status === 'cancelled' ? '已停止' : '完整交付');
  const pollsAfterTerminal = paths.filter((p) => p === '/research/tasks/a').length;
  await advance(20000);
  expect(paths.filter((p) => p === '/research/tasks/a').length).toBe(pollsAfterTerminal);
});

it('切换任务忽略迟到响应，后台任务完成通知一次', async () => {
  let finish!: (v: unknown) => void;
  const late = new Promise((resolve) => {
    finish = resolve;
  });
  let bgDone = false;
  await mount('?task=a', (p) =>
    p.endsWith('/tasks/a')
      ? bgDone
        ? { ...task, task_id: 'a', status: 'cancelled' }
        : late
      : p.endsWith('/tasks/b')
        ? { ...task, task_id: 'b', symbol: 'B股', status: bgDone ? 'cancelled' : 'running' }
        : undefined,
  );
  await act(async () => {
    history.pushState(null, '', '/?task=b');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await act(async () => finish(task));
  expect(host.textContent).toContain('B股');
  bgDone = true;
  await click('投研搭子');
  await advance(3100);
  await refresh();
  expect(host.querySelectorAll('.sr-notice')).toHaveLength(2);
});
