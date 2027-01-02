// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createCopilotApi } from './copilot-api';
import { Workbench } from './copilot-workbench';

const nowIso = '2026-12-13T08:00:00Z';
const stockWatch = {
  id: 'w1',
  symbol: '300750.SZ',
  name: '宁德时代',
  asset_type: 'stock',
  group_name: '默认自选',
  latest_close: '250.00',
  pct_chg: '2.10',
  volume: 10000,
  amount: '2500000',
  trade_date: '2026-12-12',
  is_anomaly: false,
  cache_status: 'fresh',
  watch_focus: '关注毛利率与储能订单',
  alert_enabled: false,
  quiet_start: '22:00',
  quiet_end: '08:00',
  daily_limit: 3,
  anomaly_pct_threshold: 3,
  volume_ratio_threshold: 1.8,
  created_at: nowIso,
};

let host: HTMLDivElement;
let root: Root;
let calls: { method: string; path: string; body?: Record<string, unknown> }[] = [];

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.useFakeTimers();
  sessionStorage.clear();
  calls = [];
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
});

async function mount(query: string, handler: (method: string, path: string, body?: Record<string, unknown>) => unknown) {
  history.replaceState(null, '', '/' + query);
  const api = createCopilotApi(async (url, init) => {
    const method = init?.method || 'GET';
    const path = url.replace('/api/copilot', '');
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    calls.push({ method, path, body });
    const data =
      (await handler(method, path, body)) ??
      (path.startsWith('/brief')
        ? { generated_at: nowIso, watchlist_count: 0, anomaly_count: 0, items: [], prompt_chips: [] }
        : path === '/notifications'
          ? { items: [], unread_count: 0 }
          : { items: [] });
    return data instanceof Response ? data : Response.json(data);
  });
  await act(async () => root.render(<Workbench api={api} />));
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

function button(name: string) {
  const found = [...host.querySelectorAll('button')].find(
    (b) => !b.closest('[hidden]') && (b.getAttribute('aria-label') ?? b.textContent?.trim()) === name,
  );
  expect(found, '找不到按钮 ' + name).toBeTruthy();
  return found!;
}

async function click(name: string) {
  await act(async () => {
    button(name).click();
  });
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

async function fill(ariaLabel: string, value: string) {
  const el = host.querySelector<HTMLInputElement | HTMLTextAreaElement>('[aria-label="' + ariaLabel + '"]')!;
  expect(el, '找不到输入框 ' + ariaLabel).toBeTruthy();
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

describe('个人中心与轻提醒', () => {
  it('默认只看现行记忆，切换后按时间展示只读失效观点', async () => {
    const old = {
      id: 'old', kind: 'episode', content: '看好红利', version: 1,
      valid_at: '2025-12-31T16:00:00Z', invalid_at: '2026-02-28T16:00:00Z',
    };
    const current = {
      id: 'new', kind: 'profile', content: '转向成长', version: 2,
      valid_at: old.invalid_at, invalid_at: null,
    };
    await mount('?hub=memory', (_, path) => {
      if (path.startsWith('/memory')) {
        return { items: path.includes('include_historical=true') ? [old, current] : [current] };
      }
    });
    const toggle = host.querySelector<HTMLInputElement>('input[type=checkbox]')!;
    expect(toggle.closest('label')?.textContent).toContain('显示历史已失效观点');
    expect(toggle.checked).toBe(false);
    expect(host.textContent).toContain('生效于 2026-03-01');
    expect(host.textContent).not.toContain('看好红利');
    await act(async () => toggle.click());
    const timeline = host.querySelector('[aria-label="观点演变"]')!;
    expect(timeline.textContent).toContain('生效于 2026-01-01');
    expect(timeline.textContent).toContain('已失效于 2026-03-01');
    expect(timeline.querySelector('article')?.textContent).toContain('看好红利');
    expect(timeline.querySelectorAll('textarea')).toHaveLength(1);
    await act(async () => toggle.click());
    expect(host.textContent).not.toContain('看好红利');
  });

  it('2+1 备忘录：按 profile/core/episode 分组展示并支持新建、保存、撤销与删除（无候选审批队列）', async () => {
    let items = [
      { id: 'm1', kind: 'profile', title: '风格', content: '偏重现金流', version: 2, can_undo: true, updated_at: nowIso },
      { id: 'm2', kind: 'core', title: '规则', content: '警惕应收飙升', version: 1, can_undo: false, updated_at: nowIso },
      { id: 'm3', kind: 'episode', title: '复盘', content: '12月复盘新能源', day_date: '2026-12-12', version: 1, can_undo: false, updated_at: nowIso },
    ];
    await mount('?hub=memory', (method, path, body) => {
      if (method === 'GET' && path.startsWith('/memory')) return { items };
      if (method === 'POST' && path === '/memory') {
        const created = { id: 'm4', kind: String(body?.kind), title: String(body?.title || ''), content: String(body?.content), version: 1, can_undo: false, updated_at: nowIso };
        items = [created, ...items];
        return created;
      }
      if (method === 'PATCH' && path === '/memory/m1') {
        items = items.map((x) => (x.id === 'm1' ? { ...x, content: String(body?.content), version: 3, can_undo: true } : x));
        return items[0];
      }
      if (method === 'POST' && path === '/memory/m1/undo') {
        items = items.map((x) => (x.id === 'm1' ? { ...x, content: '已恢复旧版画像', version: 4, can_undo: true } : x));
        return items[0];
      }
      if (method === 'DELETE' && path === '/memory/m2') {
        items = items.filter((x) => x.id !== 'm2');
        return { id: 'm2', status: 'deleted' };
      }
      return undefined;
    });

    expect(host.textContent).toContain('个人画像');
    expect(host.textContent).toContain('核心偏好');
    expect(host.textContent).toContain('历史经历');
    expect(host.textContent).not.toMatch(/待确认|合并预览|确认候选|拒绝/);
    expect(host.querySelector('pre')).toBeNull();

    // Create
    await fill('新记忆标题', '纪律');
    await fill('新记忆', '先看经营现金流再看净利润');
    await click('保存备忘');
    expect(calls.some((c) => c.method === 'POST' && c.path === '/memory' && c.body?.kind === 'core')).toBe(true);

    // Undo on m1
    await click('撤销');
    expect(calls.some((c) => c.method === 'POST' && c.path === '/memory/m1/undo')).toBe(true);
    expect(host.textContent).toContain('已恢复旧版画像');

    // Delete m2 (m1 is in profile, m4 & m2 are in core)
    const m2Card = [...host.querySelectorAll('article')].find((el) =>
      el.querySelector<HTMLTextAreaElement>('textarea')?.value.includes('警惕应收飙升'),
    )!;
    const m2Delete = [...m2Card.querySelectorAll('button')].find((b) => b.textContent?.trim() === '删除')!;
    await act(async () => {
      m2Delete.click();
    });
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/memory/m2')).toBe(true);
  });

  it('关注设置：仅需填写关注要点与开启开关，PATCH /watchlist/{symbol} 且无 L1-L4 重表单', async () => {
    let saved = { ...stockWatch };
    await mount('?hub=watches', (method, path, body) => {
      if (method === 'GET' && path === '/watchlist') return { items: [saved], as_of: nowIso };
      if (method === 'PATCH' && path === '/watchlist/300750.SZ') {
        saved = { ...saved, ...(body as typeof saved) };
        return saved;
      }
      return undefined;
    });

    expect(host.textContent).not.toMatch(/L1|L2|L3|L4|美元|重新授权|支持条件/);
    await fill('宁德时代关注要点', '紧盯储能毛利率与现金流公告');
    const toggle = host.querySelector<HTMLInputElement>('[aria-label="宁德时代开启异动/公告提醒"]')!;
    await act(async () => {
      toggle.click();
    });
    await click('保存设置');
    const patchCall = calls.find((c) => c.method === 'PATCH' && c.path === '/watchlist/300750.SZ');
    expect(patchCall?.body).toMatchObject({
      watch_focus: '紧盯储能毛利率与现金流公告',
      alert_enabled: true,
    });
    expect(host.textContent).toContain('提醒已开启');
  });

  it('轻提醒流：展示 LLM 2 句快评与来源外链，支持已读/忽略与一键展开深研', async () => {
    let unread = 1;
    let list: Array<{
      id: string;
      symbol: string;
      title: string;
      summary: string;
      source_url: string;
      source_title: string;
      report_id: string | null;
      read_at: string | null;
      delivered_at: string;
    }> = [
      {
        id: 'n1',
        symbol: '300750.SZ',
        title: '宁德时代新公告：2026年三季报',
        summary: '宁德时代发布三季报，经营现金流环比改善。结合你关注的毛利率要点，建议点开原文核实单季利润率变化。',
        source_url: 'https://example.invalid/q3.pdf',
        source_title: '2026年三季报原文',
        report_id: null,
        read_at: null,
        delivered_at: nowIso,
      },
    ];
    await mount('?hub=notifications', (method, path) => {
      if (method === 'GET' && path === '/notifications') return { items: list, unread_count: unread };
      if (method === 'POST' && path === '/notifications/n1/read') {
        unread = 0;
        list = list.map((x) => ({ ...x, read_at: nowIso }));
        return list[0];
      }
      if (method === 'POST' && path === '/notifications/n1/deep-research') {
        return { notification_id: 'n1', symbol: '300750.SZ', task_id: 'deep-1', report_id: null, status: 'queued' };
      }
      if (method === 'GET' && path === '/research/tasks/deep-1') {
        return { task_id: 'deep-1', symbol: '300750.SZ', status: 'running', stage: 'gather', supplement_version: 0 };
      }
      return undefined;
    });

    expect(host.textContent).toContain('经营现金流环比改善');
    const link = host.querySelector<HTMLAnchorElement>('a[href="https://example.invalid/q3.pdf"]');
    expect(link?.textContent).toContain('2026年三季报原文');
    expect(host.querySelector('pre')).toBeNull();

    // No 30s background bell polling
    const notifCallsBefore = calls.filter((c) => c.path === '/notifications').length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(65000);
    });
    expect(calls.filter((c) => c.path === '/notifications').length).toBe(notifCallsBefore);

    await click('标为已读');
    expect(calls.some((c) => c.method === 'POST' && c.path === '/notifications/n1/read')).toBe(true);

    await click('一键展开深研');
    expect(calls.some((c) => c.method === 'POST' && c.path === '/notifications/n1/deep-research')).toBe(true);
    expect(location.search).toContain('task=deep-1');
  });
});
