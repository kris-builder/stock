import { useCallback, useRef, useState } from 'react';
import { ApiError } from './api';
import { useCopilotLoad } from './copilot-ui';
import type { CopilotApi } from './copilot-api';
import { label } from './copilot-research-model';

export function message(e: unknown) {
  if (e instanceof ApiError) {
    if (e.status === 404) return '不存在或无权访问，请返回列表。';
    return label(
      e.body.code.toLowerCase(),
      e.status >= 500 ? '服务暂时不可用，请重试。' : '操作未完成，请检查标的、研究时点和预算后重试。',
    );
  }
  return '连接中断，请重试。';
}
export function useRequest<T>(api: CopilotApi, path?: string) {
  const [revision, setRevision] = useState(0);
  const load = useCallback(
    (signal: AbortSignal) =>
      api.research<T>(path!, signal).catch((e) => {
        throw Error(message(e));
      }),
    [api, path, revision],
  );
  const result = useCopilotLoad(path ? load : null);
  return {
    data: result?.data,
    feedback:
      path && !result ? (
        <p role="status">正在读取…</p>
      ) : result?.error ? (
        <p role="alert">
          {result.error}{' '}
          <button className="cp-button" onClick={() => setRevision((n) => n + 1)}>
            立即重试
          </button>
        </p>
      ) : null,
  };
}
export function useWrite() {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [notice, say] = useState('');
  async function run(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    say('');
    try {
      await action();
    } catch (e) {
      say(message(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return {
    busy,
    run,
    say,
    feedback: notice && (
      <p className="sr-alert" role="status">
        {notice}
      </p>
    ),
  };
}
export type Target = {
  tab?: 'plans' | 'tasks' | 'reports' | 'new';
  task?: string;
  report?: string;
  plan?: string;
  section?: string;
};
export type Props = { api: CopilotApi; open: (target?: Target) => void };
export function researchUrl({ task, plan, report, section }: Target) {
  const params = new URLSearchParams({ view: 'stock-research' });
  if (report) {
    params.set('report', report);
    if (section) params.set('section', section);
  } else if (task) params.set('task', task);
  else if (plan) params.set('plan', plan);
  return location.pathname + '?' + params;
}
