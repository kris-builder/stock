import { useState } from 'react';
import { createCopilotApi } from './copilot-api';
import type { CopilotApi } from './copilot-api';
import { ResearchPage } from './copilot-research';
import { WatchlistPage } from './copilot-watchlist';

const defaultApi = createCopilotApi();
const pages = [
  { id: 'research', title: '投研搭子' },
  { id: 'watchlist', title: '我的自选与持仓' },
] as const;
type Page = typeof pages[number]['id'];

export function Workbench({ api = defaultApi }: { api?: CopilotApi }) {
  const [page, setPage] = useState<Page>('research');
  const [watchlistVisited, setWatchlistVisited] = useState(false);
  const [briefRevision, setBriefRevision] = useState(0);

  function navigate(next: Page) {
    if (next === 'watchlist') setWatchlistVisited(true);
    setPage(next);
  }

  return <div className="cp-shell">
    <header className="cp-top">
      <nav className="cp-nav" aria-label="工作台导航">{pages.map(({ id, title }) =>
        <button key={id} aria-current={page === id ? 'page' : undefined} onClick={() => navigate(id)}>{title}</button>
      )}</nav>
    </header>
    <main className="cp-main">
      <h1>{page === 'research' ? '投研搭子' : '我的自选与持仓'}</h1>
      <div hidden={page !== 'research'}>
        <ResearchPage api={api} active={page === 'research'} briefRevision={briefRevision}
          openWatchlist={() => navigate('watchlist')} />
      </div>
      {watchlistVisited && <div hidden={page !== 'watchlist'}>
        <WatchlistPage api={api} onChanged={() => setBriefRevision((n) => n + 1)} />
      </div>}
    </main>
  </div>;
}
