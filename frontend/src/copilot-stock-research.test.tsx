// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { Workbench } from './copilot-workbench';
import { createCopilotApi } from './copilot-api';
import { compareReports, branches, facts, type Report } from './copilot-research-model';

const stock = { symbol: '300750.SZ', name: '宁德时代', asset_type: 'stock' };
const etf = { ...stock, symbol: '159915.SZ', name: '创业板', asset_type: 'etf' };
const as_of = '2025-04-16T07:00:00.123456Z';
const plan = {
  ...stock,
  id: 'p',
  version: 1,
  as_of,
  objective: '全面研究',
  questions: ['现金流'],
  focus_areas: [],
  depth: 'quick',
  scope: ['search_announcements', 'public_web_search'],
  effective_budget: { max_steps: 4 },
};
const task = {
  task_id: 'a',
  symbol: stock.symbol,
  status: 'running',
  stage: 'gather',
  progress: 87,
  remaining_questions: ['现金流'],
  steps: [],
  remaining: {},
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
const ref = {
  evidence_id: 'e',
  source_url: 'javascript:alert(1)',
  title: '<img onerror=alert(1)>',
  page_number: 123,
  document_id: 'd',
  cell,
};
const report: Report = {
  id: 'r',
  symbol: stock.symbol,
  created_at: as_of,
  as_of,
  summary: '摘要内容',
  delivery_status: 'partial',
  key_findings: [{ fact: '原表现金流', evidence_id: 'e' }],
  questions: [{ question: '现金流', status: 'unanswered' }],
  evidence_refs: [ref],
};
let host: HTMLDivElement, root: Root;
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
    if (init?.body)
      writes.push({
        path,
        body: JSON.parse(String(init.body)),
        key: new Headers(init.headers).get('Idempotency-Key'),
      });
    const data =
      (await respond(path)) ??
      (path.startsWith('/brief')
        ? { generated_at: as_of, watchlist_count: 0, items: [], prompt_chips: [] }
        : path === '/research/plans/p'
          ? plan
          : path.endsWith('/start')
            ? task
            : path === '/research/tasks/a'
              ? task
              : path === '/research/reports/r'
                ? report
                : path.startsWith('/symbols')
                  ? { items: [stock, etf] }
                  : { items: [] });
    return data instanceof Response ? data : Response.json(data);
  });
  await act(async () => root.render(<Workbench api={api} />));
}
const buttons = (name: string) =>
  [...host.querySelectorAll('button')].filter((b) => !b.closest('[hidden]') && b.textContent === name);
async function click(name: string, times = 1) {
  const b = buttons(name)[0];
  expect(b, name).toBeDefined();
  await act(async () => {
    for (let i = 0; i < times; i++) b.click();
  });
}
async function input(name: string, value: string) {
  const el = host.querySelector<HTMLInputElement>('[aria-label="' + name + '"]')!;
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
it('空自选、歧义候选、明确选择、默认不授权网页', async () => {
  await mount('', (p) =>
    p === '/research/plans' ? error('AMBIGUOUS_SYMBOL', 409, { candidates: [stock, etf] }) : undefined,
  );
  await click('直接研究个股');
  await input('证券代码或名称', '宁德');
  await advance(180);
  expect(paths.some((p) => p.includes('limit=10'))).toBe(true);
  await click('生成草案');
  expect(writes[0].body.scope).toEqual(expect.arrayContaining(['search_announcements']));
  expect(writes[0].body.scope).not.toContain('public_web_search');
  expect(host.textContent).toContain('多个');
  await click('宁德时代 300750.SZ · A 股');
  expect(host.textContent).toContain('已选');
});
it('自选快捷入口预填且 ETF 禁用', async () => {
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
it('恢复草案、返回、撤销授权先 PATCH 再以新版本启动，双击防重', async () => {
  const current = plan;
  await mount('?plan=p', (p) =>
    p === '/research/plans/p'
      ? writes.length
        ? { ...plan, version: 2, scope: ['search_announcements'] }
        : current
      : p.startsWith('/research/plans?')
        ? { items: [plan] }
        : undefined,
  );
  await input('问题 1', '放弃');
  await click('取消编辑');
  expect(writes).toHaveLength(0);
  await click('草案箱');
  await click('打开草案');
  expect(host.textContent).toContain('已授权公开网页');
  await act(async () => host.querySelector<HTMLInputElement>('[value="public_web_search"]')!.click());
  await click('确认并启动研究', 2);
  expect(writes.map((x) => x.body)).toEqual([
    expect.objectContaining({ questions: ['现金流'], scope: ['search_announcements'], expected_version: 1 }),
    { expected_version: 2 },
  ]);
  expect(writes.every((x) => x.key)).toBe(true);
  expect(location.search).toContain('task=a');
});
it('另存为新草案重置网页授权', async () => {
  await mount('?plan=p', (p) =>
    p === '/research/plans' || p.endsWith('/plans/copy')
      ? { ...plan, id: 'copy', scope: ['search_announcements'] }
      : undefined,
  );
  await click('另存为新草案');
  await click('生成草案');
  expect(writes[0].path).toBe('/research/plans');
  expect(writes[0].body.scope).toEqual(['search_announcements']);
});
it('版本冲突保留输入并手动基于最新保存', async () => {
  let n = 0;
  await mount('?plan=p', (p) =>
    p.endsWith('/plans/p')
      ? [
          plan,
          error('VERSION_CONFLICT'),
          { ...plan, version: 2, questions: ['新问题'] },
          { ...plan, version: 3, questions: ['本地'] },
        ][n++]
      : undefined,
  );
  await input('问题 1', '本地');
  await click('保存修改');
  expect(host.textContent).toContain('新问题');
  expect(host.textContent).toContain('本地');
  await click('基于最新版本重新保存');
  expect(writes[1].body).toMatchObject({ expected_version: 2, questions: ['本地'] });
});
it.each([false, true])('事实续研自包含且按选择继承时点 %s', async (update) => {
  await mount('?report=r&section=key_findings', (p) => (p.endsWith('/continue') ? plan : undefined));
  await click('追查此事实');
  expect(host.textContent).toContain('原表现金流');
  if (update) {
    await click('更新到新时点');
    await input('研究截止时点', '2025-04-17T15:00');
  }
  await click('生成续研草案');
  const { path, body } = writes[0];
  expect(path).toBe('/research/reports/r/continue');
  expect(body).not.toHaveProperty('section');
  expect(body.scope).not.toContain('public_web_search');
  expect(String(body.questions)).toMatch(/2024.*合并现金流量表.*经营现金流.*千元.*123/);
  if (update) expect(body.as_of).toBe('2025-04-17T15:00:00+08:00');
  else expect(body).not.toHaveProperty('as_of');
});
it('同位置换 ID、原值改变、来源换版、未覆盖与已解决分开，旧事实兼容，双分支', () => {
  const child = {
    ...report,
    id: 'c',
    parent_report_id: 'r',
    facts: [{ fact: '原表现金流', evidence_id: 'x' }],
    key_findings: [],
    evidence_refs: [{ ...ref, evidence_id: 'x' }],
    questions: [],
  };
  expect(facts(report)).toHaveLength(1);
  expect(facts({ ...report, facts: report.key_findings })).toHaveLength(1);
  expect(compareReports(report, child)).toMatchObject({
    changes: [],
    sources: [],
    questions: ['现金流 · 本版未覆盖'],
  });
  expect(
    compareReports(report, {
      ...child,
      evidence_refs: [{ ...ref, evidence_id: 'x', cell: { ...cell, current: '101' } }],
    }).changes.join(),
  ).toContain('101');
  expect(
    compareReports(report, { ...child, evidence_refs: [{ ...ref, evidence_id: 'x', document_id: 'd2' }] }).sources,
  ).toHaveLength(1);
  expect(
    compareReports(report, { ...child, questions: [{ question: '现金流', status: 'answered' }] }).questions.join(),
  ).toContain('缺口已解决');
  expect(branches(report, [child, { ...child, id: 'b' }])).toHaveLength(2);
});
it('纯文本与站内凭证，归档丢失保留卡片', async () => {
  await mount('?report=r', (p) =>
    p.endsWith('/documents/d')
      ? error('missing', 404)
      : p.endsWith('/reports/r')
        ? {
            ...report,
            evidence_refs: [
              ref,
              { ...ref, evidence_id: 'f', cell: null, source_url: 'data:text/html,bad' },
              { ...ref, evidence_id: 'g', cell: null, source_url: '/api/copilot/market/bars/300750.SZ' },
            ],
          }
        : undefined,
  );
  expect(host.querySelector('img,a[href^="javascript:"],a[href^="data:"]')).toBeNull();
  expect(host.textContent).toContain('站内行情凭证');
  expect(buttons('下载归档 PDF 原件')).toHaveLength(1);
  await click('下载归档 PDF 原件');
  expect(host.textContent).toContain('归档原件不可用');
  expect(host.textContent).toContain(ref.title);
});
it('存储不可用时按 URL 恢复，断线保留进度，补充超时后先对账', async () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw Error();
  });
  let offline = false;
  await mount('?task=a', (p) => {
    if (p.endsWith('/supplements')) throw Error();
    if (p.startsWith('/research/tasks?'))
      return { items: [{ ...task, supplements: ['补查'], supplement_version: 1 }] };
    if (offline) return error('offline', 503);
  });
  offline = true;
  await advance(2000);
  expect(host.textContent).toContain('连接中断');
  expect(host.textContent).toContain('现金流');
  offline = false;
  await refresh();
  await input('补充要求', '补查');
  await click('提交补充');
  expect(host.textContent).toContain('已入队');
  expect(writes).toHaveLength(1);
  expect(host.textContent).not.toContain('87%');
});
it.each(['cancelled', 'succeeded'])('停止与发布竞争 %s', async (status) => {
  let state = task;
  await mount('?task=a', (p) => {
    if (p.endsWith('/cancel')) {
      state = { ...task, ...{ cancel_requested_at: as_of } };
      return state;
    }
    if (p.endsWith('/tasks/a')) return state;
  });
  await click('停止研究');
  expect(host.textContent).toContain('正在安全停止');
  state = { ...task, status, ...{ report_id: 'r' } };
  await advance(2000);
  expect(host.textContent).toContain(status === 'cancelled' ? '已停止' : '部分完成');
  expect(buttons('查看报告').length > 0).toBe(status === 'succeeded');
});
it.each([
  ['zero_evidence', '无有效公开证据'],
  ['budget_exhausted', '预算耗尽'],
  ['404', '不存在或无权访问'],
])('可恢复错误 %s', async (code, label) => {
  await mount('?task=a', (p) =>
    p.endsWith('/tasks/a')
      ? code === '404'
        ? error(code, 404)
        : { ...task, status: 'failed', error_code: code }
      : p.endsWith('/retry')
        ? { task_id: 'b' }
        : undefined,
  );
  expect(host.textContent).toContain(label);
  if (code === '404') {
    await advance(16000);
    expect(paths.filter((p) => p.endsWith('/tasks/a'))).toHaveLength(1);
  } else {
    await click('重试任务');
    expect(location.search).toContain('task=b');
  }
});
it('切换任务忽略迟到响应，跨页双任务通知各一次', async () => {
  let finish!: (v: unknown) => void;
  const late = new Promise((resolve) => {
    finish = resolve;
  });
  await mount('?task=a', (p) =>
    p.endsWith('/tasks/a')
      ? late
      : p.endsWith('/tasks/b')
        ? { ...task, task_id: 'b', symbol: 'B股' }
        : p.startsWith('/research/tasks?')
          ? { items: ['a', 'b'].map((task_id) => ({ ...task, task_id, status: 'cancelled' })) }
          : undefined,
  );
  await act(async () => {
    history.pushState(null, '', '/?task=b');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await act(async () => finish(task));
  expect(host.textContent).toContain('B股');
  await click('投研搭子');
  await advance(5000);
  await refresh();
  expect(host.querySelectorAll('.sr-notice')).toHaveLength(2);
});
it('来源清空阻断保存，明确授权后不改写问题或添加专项', async () => {
  await mount('?plan=p', (p) =>
    p.endsWith('/plans/p') && writes.length ? { ...plan, version: 2, scope: ['public_web_search'] } : undefined,
  );
  const toggle = async (value: string) =>
    act(async () => host.querySelector<HTMLInputElement>('[value="' + value + '"]')!.click());
  await toggle('public_web_search');
  await toggle('search_announcements');
  await click('保存修改');
  expect(writes).toHaveLength(0);
  expect(host.textContent).toContain('至少勾选');
  await toggle('public_web_search');
  await click('保存修改');
  expect(writes[0].body).toEqual({
    scope: ['public_web_search'],
    objective: plan.objective,
    questions: ['现金流'],
    focus_areas: [],
    budget: plan.effective_budget,
    expected_version: 1,
  });
});
it('对账未找到补充时只允许手动复用原幂等键', async () => {
  await mount('?task=a', (p) => {
    if (p.endsWith('/supplements') && writes.length === 1) throw Error();
    if (p.startsWith('/research/tasks?')) return { items: [{ ...task, supplements: [] }] };
  });
  await input('补充要求', '第二问');
  await click('提交补充');
  await advance(6000);
  expect(writes).toHaveLength(1);
  expect(host.textContent).toContain('手动');
  await click('提交补充');
  expect(writes[1].key).toBe(writes[0].key);
});
it('未决请求不重叠，补充撞上发布时引导续研', async () => {
  let finish!: (value: unknown) => void;
  const pending = new Promise((resolve) => {
    finish = resolve;
  });
  await mount('?task=a', (p) =>
    p.endsWith('/tasks/a') ? pending : p.endsWith('/supplements') ? error('TASK_ALREADY_FINISHED') : undefined,
  );
  await advance(12000);
  expect(paths.filter((p) => p.endsWith('/tasks/a'))).toHaveLength(1);
  await act(async () => finish(task));
  await input('补充要求', '核对');
  await click('提交补充');
  expect(host.textContent).toContain('前往报告继续研究');
});
it('报告库按生成日和标的过滤，稳定链接保留单一章节', async () => {
  await mount('?task=a', (p) => (p.startsWith('/research/reports?') ? { items: [report] } : undefined));
  await click('报告库');
  expect(host.textContent).toContain('报告生成日');
  await input('标的代码（含交易所）', '300750.sz');
  await input('起始日', '2025-01-01');
  await input('结束日', '2025-04-16');
  await click('查询');
  expect(paths).toContain(
    '/research/reports?symbol=300750.SZ&from_date=2025-01-01&to_date=2025-04-16&page=1&limit=20',
  );
  await click('阅读报告');
  await click('证据来源');
  expect(location.search).toBe('?view=stock-research&report=r&section=evidence_refs');
});
it('文字事实不猜测配对，口径差异单独提示', () => {
  const prior = { ...report, evidence_refs: [{ ...ref, cell: undefined }] };
  const diff = compareReports(prior, {
    ...prior,
    as_of: '2025-05-01',
    key_findings: [{ fact: '另一段原文', evidence_id: 'e' }],
  });
  expect(diff).toMatchObject({ different: true, changes: [], left: ['原表现金流'], right: ['另一段原文'] });
});

it('390px 报告跟踪只在明确确认后提交',async()=>{
  vi.stubGlobal('innerWidth',390)
  await mount('?report=r')
  await click('持续跟踪')
  expect(writes).toHaveLength(0)
  await click('确认开启跟踪')
  expect(writes[0]).toMatchObject({path:'/research/reports/r/watch',body:{level:3,authorized:true}})
  vi.unstubAllGlobals()
})

it('提醒可忽略、暂停和打开原报告',async()=>{
  await mount('?hub=notifications',path=>path==='/notifications'?{items:[{id:'n',report_id:'r',parent_report_id:'p',payload_json:{}}]}:undefined)
  await click('暂停跟踪')
  await click('忽略')
  await click('展开报告')
  expect(location.search).toContain('report=r')
  expect(paths).toContain('/notifications/n/dismiss')
  expect(paths).toContain('/notifications/n/pause-goal')
})

it('画像合并确认同时带两个版本',async()=>{
  await mount('?hub=memory',p=>p.includes('merge-preview')?{content:'合并后',expected_version:3,base_version:2}:p.startsWith('/memory?')?{items:[{id:'m',kind:'profile',status:'candidate',version:3,content:'提案'}]}:undefined)
  await click('合并预览')
  await click('确认候选')
  expect(writes[0].body).toMatchObject({expected_version:3,expected_base_version:2,final_content:'合并后'})
})

it('目标暂停和任务恢复',async()=>{
  await mount('?hub=goals',p=>p==='/goals'?{items:[{id:'g',version:2,status:'active',title:'现金流'}]}:p==='/tasks'?{items:[{id:'a',task_type:'stock_research'}]}:undefined)
  await click('暂停')
  expect(writes[0].body).toEqual({expected_version:2,status:'paused'})
  await click('任务详情')
  expect(location.search).toContain('task=a')
})


it('记忆新建、编辑、拒绝、遗忘均提交当前版本',async()=>{
  await mount('?hub=memory',p=>p.startsWith('/memory?')?{items:[
    {id:'m',kind:'profile',status:'confirmed',version:7,content:'原文'},
    {id:'c',kind:'profile',status:'candidate',version:2,content:'提议'},
  ]}:undefined)
  await input('新记忆','新的内容')
  await click('新建记忆')
  await input('记忆内容','改后')
  await click('保存修改')
  await click('拒绝')
  await click('遗忘')
  expect(writes.map(w=>[w.path,w.body])).toEqual([
    ['/memory',{kind:'profile',content:'新的内容'}],
    ['/memory/m',{expected_version:7,content:'改后'}],
    ['/memory/c/reject',{expected_version:2}],
    ['/memory/m/forget',{expected_version:7}],
  ])
})
it('暂停目标能恢复或取消，静默偏好单独更新',async()=>{
  await mount('?hub=goals',p=>p==='/goals'?{items:[{id:'g',version:4,status:'paused',title:'现金流',task_payload:{symbol:stock.symbol}}]}:undefined)
  await click('恢复')
  await click('取消跟踪')
  await click('保存通知偏好')
  expect(writes.map(w=>w.body.status)).toEqual(['active','cancelled',undefined])
  expect(writes[2].body).toMatchObject({expected_version:4,notification_prefs:{quiet_start:'22:00',quiet_end:'08:00'}})
})
it('产物和主动提醒都使用研究页同一个报告',async()=>{
  await mount('?hub=artifacts',p=>p==='/artifacts'?{items:[{task_id:'a',report_id:'r',summary:'核实结果'}]}:undefined)
  await click('展开报告')
  expect(location.search).toContain('report=r')
  expect(host.textContent).toContain('摘要内容')
})
it.each(['event','scheduler'])('静默期的 %s 任务不会弹出完成条',async source_channel=>{
  await mount('?task=a',p=>p==='/research/tasks/a'?{...task,source_channel,status:'succeeded',report_id:'r'}:undefined)
  expect(host.querySelector('.sr-notice')).toBeNull()
})

it('假设更新章节可直达并核对原观点和原因',async()=>{
  await mount('?report=r&section=hypothesis_updates',p=>p==='/research/reports/r'?{...report,
    hypothesis_updates:[{hypothesis:'现金流改善',prior_view:'原始判断',status:'weakened',reason:'低于授权观察线',new_evidence_summary:'本期原表',next_checks:['下一次披露']}]}:undefined)
  const updates=host.querySelector('#hypothesis_updates')
  expect(updates?.textContent).toContain('原始判断')
  expect(updates?.textContent).toContain('低于授权观察线')
  await click('假设更新')
  expect(location.search).toContain('section=hypothesis_updates')
})
it('展开提醒先等已读写入，再跳转并刷新角标', async () => {
  let acknowledge!: () => void;
  let unread = 1;
  const pending = new Promise<void>((resolve) => { acknowledge = resolve; });
  await mount('?hub=notifications', async (path) => {
    if (path === '/notifications/n/read') {
      await pending;
      unread = 0;
      return {};
    }
    if (path === '/notifications') return {
      unread_count: unread,
      items: [{ id: 'n', report_id: 'r', parent_report_id: 'p', payload_json: {} }],
    };
  });
  await click('展开报告');
  expect(location.search).toContain('hub=notifications');
  await act(async () => acknowledge());
  expect(location.search).toContain('report=r');
  expect(host.querySelector('[aria-label="主动提醒 0"]')).toBeTruthy();
});
