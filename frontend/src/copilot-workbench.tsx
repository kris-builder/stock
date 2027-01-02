import { Component, lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { createCopilotApi, type CopilotApi } from './copilot-api';
import { ResearchPage } from './copilot-research';
import { personalTabs, researchUrl, type Hub, type Target } from './copilot-research-common';
import { label, shanghai, type Report, type Security } from './copilot-research-model';
import { useTaskMonitor } from './copilot-research-monitor';

const StockResearch = lazy(() => import('./copilot-stock-research'));
const WatchlistPage = lazy(() => import('./copilot-watchlist'));
const Personal = lazy(() => import('./copilot-personal'));

class LazyBoundary extends Component<{ label: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed) {
      return (
        <div className="cp-paper" role="alert">
          <p>{this.props.label}加载失败，请重试。</p>
          <button className="cp-button" onClick={() => this.setState({ failed: false })}>
            重试加载
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const defaultApi = createCopilotApi();
const pages = [
  { id: 'research', title: '投研搭子' },
  { id: 'stock-research', title: '个股深度研究' },
  { id: 'watchlist', title: '我的自选与持仓' },
] as const;
type Page = (typeof pages)[number]['id'] | Hub;

function route(): { page: Page; target: Target; seed?: Security } {
  const q = new URLSearchParams(location.search);
  const hub = q.get('hub');
  if (hub && Object.hasOwn(personalTabs, hub)) return { page: hub as Hub, target: {} };
  if (q.get('view') === 'watchlist') return { page: 'watchlist', target: {} };
  for (const key of ['report', 'task'] as const) {
    const id = q.get(key);
    if (id)
      return {
        page: 'stock-research',
        target: { [key]: id, ...(key === 'report' && { section: q.get('section') || undefined }) },
      };
  }
  return { page: q.get('view') === 'stock-research' ? 'stock-research' : 'research', target: {} };
}

export function Workbench({ api = defaultApi }: { api?: CopilotApi }) {
  const [current, setRoute] = useState(route);
  const { page, target, seed } = current;
  const latest = useRef(current);
  useEffect(() => {
    latest.current = current;
  }, [current]);
  const [watchlistVisited, setWatchlistVisited] = useState(page === 'watchlist');
  const [count, setCount] = useState(0);
  const unreadSeq = useRef(0);
  const setUnreadCount = useCallback((next: number) => {
    unreadSeq.current += 1;
    setCount(next);
  }, []);
  const [briefRevision, setBriefRevision] = useState(0);
  const [chatTasks, setChatTasks] = useState<string[]>([]);
  const [pendingPrompt, setPendingPrompt] = useState<{ id: number; text: string } | null>(null);
  const promptSeq = useRef(0);
  const monitor = useTaskMonitor(api, target.task || '');

  // Event-driven unread badge sync: refresh on route change or research task completion;
  // when on notifications tab, Personal owns the fetch to avoid competing responses.
  useEffect(() => {
    if (page === 'notifications') return;
    let active = true;
    const seq = ++unreadSeq.current;
    api
      .personal<{ unread_count: number }>('notifications')
      .then((r) => {
        if (active && seq === unreadSeq.current) setCount(r.unread_count || 0);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [api, page, monitor.completedCount]);

  useEffect(() => {
    const pop = () => setRoute(route());
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, []);

  function navigate(nextPage: Page, nextTarget: Target = {}, nextSeed?: Security) {
    if (nextPage === 'watchlist') setWatchlistVisited(true);
    history.pushState(
      null,
      '',
      nextPage === 'stock-research'
        ? researchUrl(nextTarget)
        : location.pathname +
            (nextPage in personalTabs
              ? '?hub=' + nextPage
              : nextPage === 'watchlist'
                ? '?view=watchlist'
                : ''),
    );
    setRoute({ page: nextPage, target: nextTarget, seed: nextSeed });
  }

  function open(nextTarget: Target = {}, nextSeed?: Security) {
    if (latest.current !== current) {
      if (nextTarget.task) monitor.watch([nextTarget.task]);
      return;
    }
    navigate('stock-research', nextTarget, nextSeed);
  }

  const chatWithReport = useCallback((report: Report) => {
    const snippet = report.summary.trim().slice(0, 140);
    const text = `结合 ${report.symbol} 研报（截止 ${shanghai(report.as_of)}，结论：${snippet}），请帮我进一步分析：`;
    setPendingPrompt({ id: ++promptSeq.current, text });
    history.pushState(null, '', location.pathname);
    setRoute({ page: 'research', target: {} });
  }, []);

  const consumePrompt = useCallback(() => setPendingPrompt(null), []);

  return (
    <div className="cp-shell">
      <header className="cp-top">
        <nav className="cp-nav" aria-label="工作台导航">
          {pages.map(({ id, title }) => (
            <button key={id} aria-current={page === id ? 'page' : undefined} onClick={() => navigate(id)}>
              {title}
            </button>
          ))}
        </nav>
        <div className="cp-personal-actions">
          <button aria-label={'主动提醒 ' + count} onClick={() => navigate('notifications')}>
            🔔 {count}
          </button>
          <button onClick={() => navigate('memory')}>个人中心</button>
        </div>
      </header>
      <main className="cp-main">
        <div aria-live="polite">
          {monitor.backgroundError && (
            <button className="cp-button" onClick={monitor.refresh}>
              后台连接中断，自动重连中 · 立即重试
            </button>
          )}
          {monitor.notices
            .filter((t) => !chatTasks.includes(t.task_id))
            .map((t) => (
              <div className="sr-notice cp-actions" key={t.task_id}>
                <button
                  onClick={() => {
                    monitor.dismiss(t.task_id);
                    open(
                      t.status === 'succeeded' && t.report_id ? { report: t.report_id } : { task: t.task_id },
                    );
                  }}
                >
                  {t.symbol} 研究{label(t.status)} ·{' '}
                  {t.status === 'succeeded' && t.report_id ? '打开报告' : '任务详情'}
                </button>
                <button aria-label="关闭通知" onClick={() => monitor.dismiss(t.task_id)}>
                  ×
                </button>
              </div>
            ))}
        </div>
        <h1>{pages.find((p) => p.id === page)?.title ?? personalTabs[page as Hub]}</h1>
        {Object.hasOwn(personalTabs, page) && (
          <LazyBoundary label="个人中心">
            <Suspense fallback={<p className="cp-meta" role="status">正在加载个人中心…</p>}>
              <Personal
                key={page}
                api={api}
                tab={page as Hub}
                navigate={navigate}
                open={open}
                watch={monitor.watch}
                count={setUnreadCount}
              />
            </Suspense>
          </LazyBoundary>
        )}
        <div hidden={page !== 'research'}>
          <ResearchPage
            monitor={monitor}
            open={open}
            setChatTasks={setChatTasks}
            api={api}
            active={page === 'research'}
            briefRevision={briefRevision}
            openStock={() => open()}
            openWatchlist={() => navigate('watchlist')}
            pendingPrompt={pendingPrompt}
            onConsumePrompt={consumePrompt}
          />
        </div>
        {page === 'stock-research' && (
          <LazyBoundary label="个股深度研究">
            <Suspense fallback={<p className="cp-meta" role="status">正在加载深度研究…</p>}>
              <StockResearch
                key={
                  target.task
                    ? 'task:' + target.task
                    : target.report
                      ? 'report:' + target.report
                      : seed?.symbol || 'new'
                }
                api={api}
                target={target}
                open={open}
                seed={seed}
                monitor={monitor}
                onChatWithReport={chatWithReport}
              />
            </Suspense>
          </LazyBoundary>
        )}
        {watchlistVisited && (
          <div hidden={page !== 'watchlist'}>
            <LazyBoundary label="自选与持仓">
              <Suspense fallback={<p className="cp-meta" role="status">正在加载自选与持仓…</p>}>
                <WatchlistPage
                  api={api}
                  openStock={(item) => open({}, item)}
                  onChanged={() => setBriefRevision((n) => n + 1)}
                />
              </Suspense>
            </LazyBoundary>
          </div>
        )}
      </main>
    </div>
  );
}
