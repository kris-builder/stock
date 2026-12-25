import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from './api';
import type { CopilotApi } from './copilot-api';
import { active, type Task } from './copilot-research-model';

function recent() {
  try {
    return sessionStorage.getItem('research-task') || '';
  } catch {
    return '';
  }
}
export function useTaskMonitor(api: CopilotApi, focus: string) {
  const [watched, setWatched] = useState(() => new Set([recent()].filter(Boolean)));
  const [detail, setDetail] = useState<Task>();
  const [missing, setMissing] = useState('');
  const [offline, setOffline] = useState(false);
  const [backgroundError, setBackgroundError] = useState(false);
  const [notices, setNotices] = useState<Task[]>([]);
  const seen = useRef(new Set<string>());
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((n) => n + 1), []);
  const watch = useCallback(
    (ids: string[]) =>
      setWatched((prev) => {
        if (ids.every((id) => prev.has(id))) return prev;
        return new Set([...prev, ...ids]);
      }),
    [],
  );
  useEffect(() => {
    try {
      const id = Array.from(watched).at(-1);
      if (id) sessionStorage.setItem('research-task', id);
      else sessionStorage.removeItem('research-task');
    } catch {
      /* URL 和服务端列表始终可用 */
    }
  }, [watched]);
  const finish = useCallback((id: string, t?: Task) => {
    setWatched((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    if (t && !['event','scheduler'].includes(t.source_channel || '') && !seen.current.has(id + ':' + t.status)) {
      seen.current.add(id + ':' + t.status);
      setNotices((prev) => [...prev, t]);
    }
  }, []);
  const generation = useRef(0);
  useEffect(() => {
    setDetail(undefined);
    setMissing('');
    setOffline(false);
    if (focus) watch([focus]);
  }, [focus, watch]);
  const terminal = detail?.task_id === focus && !active(detail);
  useEffect(() => {
    if (!focus || terminal || missing === focus) return;
    const seq = ++generation.current;
    const ctrl = new AbortController();
    let failures = 0,
      timer: number;
    async function poll() {
      try {
        const t = await api.research<Task>('tasks/' + encodeURIComponent(focus), ctrl.signal);
        if (ctrl.signal.aborted || seq !== generation.current) return;
        if (t.task_id !== focus) throw Error();
        setDetail(t);
        setOffline(false);
        failures = 0;
        if (!active(t)) {
          finish(focus, t);
          return;
        }
      } catch (e) {
        if (ctrl.signal.aborted) return;
        if (e instanceof ApiError && e.status === 404) {
          finish(focus);
          setMissing(focus);
          setOffline(false);
          return;
        }
        setOffline(true);
        failures++;
      }
      timer = window.setTimeout(poll, Math.min(15000, 2000 * 2 ** failures));
    }
    void poll();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [api, focus, revision, terminal, missing, finish]);

  useEffect(() => {
    setBackgroundError(false);
    const ids = [...watched].filter((id) => id !== focus);
    if (!ids.length) return;
    const ctrl = new AbortController();
    let failures = 0,
      timer: number;
    async function poll() {
      try {
        const { items } = await api.research<{ items: Task[] }>('tasks?limit=20', ctrl.signal);
        if (ctrl.signal.aborted) return;
        for (const id of ids) {
          let t = items.find((x) => x.task_id === id);
          // A long-running task can fall off the newest page.
          if (!t) {
            try {
              t = await api.research<Task>('tasks/' + encodeURIComponent(id), ctrl.signal);
            } catch (e) {
              if (ctrl.signal.aborted) return;
              if (e instanceof ApiError && e.status === 404) {
                finish(id);
                continue;
              }
              throw e;
            }
          }
          if (ctrl.signal.aborted) return;
          if (t.task_id === id && !active(t)) finish(id, t);
        }
        setBackgroundError(false);
        failures = 0;
      } catch {
        if (ctrl.signal.aborted) return;
        setBackgroundError(true);
        failures++;
      }
      timer = window.setTimeout(poll, Math.min(15000, 5000 * 2 ** failures));
    }
    timer = window.setTimeout(poll, revision ? 0 : 5000);
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [api, watched, focus, revision, finish]);
  useEffect(() => {
    window.addEventListener('online', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.removeEventListener('online', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [refresh]);
  return {
    watched,
    task: detail?.task_id === focus ? detail : undefined,
    missing: missing === focus,
    offline,
    backgroundError,
    refresh,
    watch,
    notices,
    dismiss: (id: string) => setNotices((prev) => prev.filter((t) => t.task_id !== id)),
  };
}
export type Monitor = ReturnType<typeof useTaskMonitor>;
