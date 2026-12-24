import { useEffect, useRef, useState } from 'react';
import { createCopilotApi, type CopilotApi } from './copilot-api';
import { ResearchPage } from './copilot-research';
import { WatchlistPage } from './copilot-watchlist';
import { StockResearch, type Target, researchUrl } from './copilot-stock-research';
import { label, type Security } from './copilot-research-model';
import { useTaskMonitor } from './copilot-research-monitor';

const defaultApi = createCopilotApi();
const pages = [
  { id: 'research', title: '投研搭子' },
  { id: 'stock-research', title: '个股深度研究' },
  { id: 'watchlist', title: '我的自选与持仓' },
] as const;
type Page = (typeof pages)[number]['id'];
function route(): { page: Page; target: Target; seed?: Security } {
  const q = new URLSearchParams(location.search);
  for (const key of ['report', 'task', 'plan'] as const) {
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
  const [watchlistVisited, setWatchlistVisited] = useState(false);
  const [briefRevision, setBriefRevision] = useState(0);
  const [chatTasks,setChatTasks] = useState<string[]>([]);
  const monitor = useTaskMonitor(api, target.task || '');
  useEffect(() => {
    const pop = () => setRoute(route());
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, []);
  function navigate(page: Page, target: Target = {}, seed?: Security) {
    if (page === 'watchlist') setWatchlistVisited(true);
    history.pushState(null, '', page === 'stock-research' ? researchUrl(target) : location.pathname);
    setRoute({ page, target, seed });
  }
  function open(target: Target = {}, seed?: Security) {
    if (latest.current !== current) {
      // A write can complete after the user has already left the editor.
      if (target.task) monitor.watch([target.task]);
      return;
    }
    navigate('stock-research', target, seed);
  }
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
      </header>
      <main className="cp-main">
        <div aria-live="polite">
          {monitor.backgroundError && (
            <button className="cp-button" onClick={monitor.refresh}>
              后台连接中断，自动重连中 · 立即重试
            </button>
          )}
          {monitor.notices.filter(t => !chatTasks.includes(t.task_id)).map((t) => (
            <div className="sr-notice cp-actions" key={t.task_id}>
              <button
                onClick={() => {
                  monitor.dismiss(t.task_id);
                  open(t.status === 'succeeded' && t.report_id ? { report: t.report_id } : { task: t.task_id });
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
        <h1>{pages.find((p) => p.id === page)?.title}</h1>
        <div hidden={page !== 'research'}>
          <ResearchPage monitor={monitor} open={open} setChatTasks={setChatTasks}
            api={api}
            active={page === 'research'}
            briefRevision={briefRevision}
            openStock={() => open()}
            openWatchlist={() => navigate('watchlist')}
          />
        </div>
        {page === 'stock-research' && (
          <StockResearch
            key={
              target.task
                ? 'task:' + target.task
                : target.report
                  ? 'report:' + target.report
                  : target.plan
                    ? 'plan:' + target.plan
                    : seed?.symbol || 'new'
            }
            api={api}
            target={target}
            open={open}
            seed={seed}
            monitor={monitor}
          />
        )}
        {watchlistVisited && (
          <div hidden={page !== 'watchlist'}>
            <WatchlistPage
              api={api}
              openStock={(item) => open({}, item)}
              onChanged={() => setBriefRevision((n) => n + 1)}
            />
          </div>
        )}
      </main>
    </div>
  );
}
