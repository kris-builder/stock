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
  const [completedCount, setCompletedCount] = useState(0);
  const seen = useRef(new Set<string>());
  const watchedRef = useRef(watched);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    watchedRef.current = watched;
    try {
      const id = Array.from(watched).at(-1);
      if (id) sessionStorage.setItem('research-task', id);
      else sessionStorage.removeItem('research-task');
    } catch {
      /* URL 和服务端列表始终可用 */
    }
  }, [watched]);

  const refresh = useCallback(() => setRevision((n) => n + 1), []);

  const watch = useCallback(
    (ids: string[]) =>
      setWatched((prev) => {
        const clean = ids.filter(Boolean);
        if (!clean.length || clean.every((id) => prev.has(id))) return prev;
        return new Set([...prev, ...clean]);
      }),
    [],
  );

  const finish = useCallback((id: string, t?: Task) => {
    setWatched((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    if (t) {
      setCompletedCount((n) => n + 1);
      if (
        !['event', 'scheduler'].includes(t.source_channel || '') &&
        !seen.current.has(id + ':' + t.status)
      ) {
        seen.current.add(id + ':' + t.status);
        setNotices((prev) => [...prev, t]);
      }
    }
  }, []);

  const generation = useRef(0);

  useEffect(() => {
    setDetail(undefined);
    setMissing('');
    setOffline(false);
    if (focus) watch([focus]);
  }, [focus, watch]);

  const focusTerminal = detail?.task_id === focus && !active(detail);
  const needFocus = Boolean(focus && !focusTerminal && missing !== focus);
  const activeKey = [...watched]
    .filter((id) => (id === focus ? needFocus : true))
    .sort()
    .join(',');

  // Single on-demand poller: polls only while active tasks exist; zero polling when idle.
  useEffect(() => {
    const ids = activeKey ? activeKey.split(',') : [];
    if (needFocus && !ids.includes(focus)) ids.unshift(focus);
    if (!ids.length) {
      setBackgroundError(false);
      return;
    }

    const seq = ++generation.current;
    const ctrl = new AbortController();
    let failures = 0;
    let timer: number | undefined;

    async function poll() {
      let hadFocusError = false;
      let hadBackgroundError = false;
      let remainingActive = 0;

      for (const id of ids) {
        if (ctrl.signal.aborted || seq !== generation.current) return;
        const isFocus = id === focus;
        try {
          const t = await api.research<Task>('tasks/' + encodeURIComponent(id), ctrl.signal);
          if (ctrl.signal.aborted || seq !== generation.current) return;
          if (t.task_id !== id) throw new Error('task_id mismatch');
          if (isFocus) {
            setDetail(t);
            setOffline(false);
          }
          if (!active(t)) {
            finish(id, t);
          } else {
            remainingActive++;
          }
        } catch (e) {
          if (ctrl.signal.aborted || seq !== generation.current) return;
          if (e instanceof ApiError && e.status === 404) {
            finish(id);
            if (isFocus) {
              setMissing(id);
              setOffline(false);
            }
            continue;
          }
          remainingActive++;
          if (isFocus) {
            hadFocusError = true;
            setOffline(true);
          } else {
            hadBackgroundError = true;
          }
        }
      }

      if (ctrl.signal.aborted || seq !== generation.current) return;
      setBackgroundError(hadBackgroundError);
      if (remainingActive === 0) return;

      if (hadFocusError || hadBackgroundError) failures++;
      else failures = 0;

      const baseMs = needFocus ? 2000 : 3000;
      timer = window.setTimeout(poll, Math.min(15000, baseMs * 2 ** failures));
    }

    const immediate = needFocus || revision > 0;
    if (immediate) void poll();
    else timer = window.setTimeout(poll, 3000);

    return () => {
      ctrl.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [api, activeKey, focus, needFocus, revision, finish]);

  useEffect(() => {
    const onWake = () => {
      if (watchedRef.current.size > 0) refresh();
    };
    window.addEventListener('online', onWake);
    window.addEventListener('focus', onWake);
    return () => {
      window.removeEventListener('online', onWake);
      window.removeEventListener('focus', onWake);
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
    completedCount,
    dismiss: (id: string) => setNotices((prev) => prev.filter((t) => t.task_id !== id)),
  };
}
export type Monitor = ReturnType<typeof useTaskMonitor>;
