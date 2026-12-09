import { lazy, Suspense, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { createApi, createIdempotencyKeys } from './api';
import { createDemoTransport } from './demo';
import type { BacktestReport, StrategyDetail, StrategyItem } from './contract';
import { BacktestForm, Diagnostics } from './diagnostics';
import { Market } from './market';
import { Paper, Promote } from './paper';
import { Research } from './research';
import { Risk } from './risk';
import { ErrorNotice, Panel, RequestId } from './ui';
import './styles.css';

const MLWorkbench = lazy(() => import('./ml').then(({ MLWorkbench }) => ({ default: MLWorkbench })));

const pages = {
  market: { title: '行情数仓', glyph: '▥', description: '同步 A 股 ETF 日线并核对复权行情。' },
  research: { title: '策略研发', glyph: '◇', description: '提交策略想法并追踪沙箱、回测和反思过程。' },
  risk: { title: '量化风控', glyph: '⬡', description: '查看 ETF 风控辩论、仓位建议和原始引证。' },
  diagnostics: { title: '量化诊断', glyph: '∿', description: '查看策略表现、样本外验证与模拟盘晋升门禁。' },
  ml: { title: '量化模型', glyph: '◈', description: '滚动机器学习多因子训练、样本外 IC 诊断与模拟盘晋升。' },
  paper: { title: '模拟盘', glyph: '▤', description: '查看账户权益、可用与冻结持仓以及日终撮合记录。' },
} as const;
type Page = keyof typeof pages;

function Workbench({ demo, setDemo }: { demo: boolean; setDemo: (value: boolean) => void }) {
  const [api] = useState(() => createApi(demo ? createDemoTransport() : undefined));
  const [keys] = useState(createIdempotencyKeys);
  const [page, setPage] = useState<Page>('market');
  const [researchVisited, setResearchVisited] = useState(false);
  const [riskVisited, setRiskVisited] = useState(false);
  const [mlVisited, setMlVisited] = useState(false);
  const [mlBenchmarks, setMlBenchmarks] = useState<Record<string, string>>({});
  const [prompt, setPrompt] = useState(demo ? '验证沪深 300 ETF 的动量轮动策略，并检查不同市况下的表现。' : '');
  const [strategyId, setStrategyId] = useState('');
  const [promotion, setPromotion] = useState<{ portfolioId: string; requestId: string | null } | null>(null);
  const [strategies, setStrategies] = useState<StrategyItem[]>([]);
  const [strategy, setStrategy] = useState<StrategyDetail | null>(null);
  const [revision, setRevision] = useState(0);
  const [list, setList] = useState<{ error: unknown; id: string | null } | null>(null);
  const [detail, setDetail] = useState<{ error: unknown; id: string | null } | null>(null);
  const [researchUnlinked, setResearchUnlinked] = useState(false);

  function navigate(destination: Page) {
    if (destination === 'research') setResearchVisited(true);
    if (destination === 'ml') setMlVisited(true);
    if (destination === 'risk') setRiskVisited(true);
    if (destination === 'diagnostics' || destination === 'paper') setRevision((value) => value + 1);
    setPage(destination);
  }

  function openResearch(suggestion: string) {
    setPrompt(suggestion);
    navigate('research');
  }

  useEffect(() => {
    if (page === 'market' || page === 'risk' || page === 'ml') return;
    let current = true;
    setList(null);
    api.strategies().then(({ data, requestId }) => {
      if (!current) return;
      setStrategies(data.items);
      setList({ id: requestId, error: null });
    }, (error) => { if (current) setList({ id: null, error }); });
    return () => { current = false; };
  }, [api, page, revision]);

  const selectedId = strategyId || strategies[0]?.strategy_id || '';
  useEffect(() => {
    if (page !== 'diagnostics' || !selectedId) return;
    let current = true;
    setDetail(null);
    api.strategy(selectedId).then(({ data, requestId }) => {
      if (!current) return;
      setStrategy(data);
      setDetail({ id: requestId, error: null });
    }, (error) => { if (current) setDetail({ id: null, error }); });
    return () => { current = false; };
  }, [api, page, selectedId, revision]);

  const current = strategy?.strategy_id === selectedId ? strategy : null;
  function updateReport(report: BacktestReport, requestId: string | null) {
    setStrategy((item) => item?.strategy_id === report.strategy_id ? {
      ...item, latest_report: report, trials_count: report.trials_count,
    } : item);
    setDetail({ id: requestId, error: null });
    setRevision((value) => value + 1);
  }

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-icon" aria-hidden="true">∿</span><h1>量化工作台</h1></div>
      <nav aria-label="工作台导航">{(Object.keys(pages) as Page[]).map((key) =>
        <button type="button" key={key} aria-current={page === key ? 'page' : undefined} onClick={() => navigate(key)}>
          <span aria-hidden="true">{pages[key].glyph}</span>{pages[key].title}
        </button>)}</nav>
    </aside>
    <main className="main">
      <header className="page-heading">
        <div><h2>{pages[page].title}</h2><p>{pages[page].description}</p></div>
        <label className="mode-picker"><span className={'mode-dot ' + (demo ? 'demo' : '')} aria-hidden="true" />
          <span className="sr-only">API 模式</span>
          <select value={demo ? 'demo' : 'live'} onChange={(event) => setDemo(event.target.value === 'demo')}>
            <option value="live">Live API</option><option value="demo">Contract Demo Mode</option>
          </select>
        </label>
      </header>
      {demo && <div className="notice demo-notice" role="status">契约演示模式 · 使用本地样本，切回 Live API 后连接后端。</div>}
      {page === 'market' && <Market api={api} keys={keys} demo={demo} onResearch={openResearch} />}
      {researchVisited && <div hidden={page !== 'research'}>
        <Research api={api} demo={demo} strategies={strategies} prompt={prompt} onPromptChange={setPrompt} onComplete={(id) => {
          setResearchUnlinked(!id);
          setStrategyId(id ?? '');
          navigate('diagnostics');
        }} />
      </div>}
      {riskVisited && <div hidden={page !== 'risk'}><Risk api={api} keys={keys} demo={demo} /></div>}
      {page === 'diagnostics' && <div className="stack">
        <Panel title="策略报告" beside={<button type="button" className="button secondary"
          onClick={() => setRevision((value) => value + 1)}>刷新策略</button>}>
          {researchUnlinked && <p className="muted">研发已结束。该事件未返回策略编号，请从列表选择本次策略。</p>}
          {strategies.length > 0 || current ? <div className="form-row">
            <label>策略<select value={selectedId} onChange={(event) => { setStrategyId(event.target.value); setResearchUnlinked(false); }}>
              {selectedId && !strategies.some((item) => item.strategy_id === selectedId) && <option value={selectedId}>{current?.name ?? selectedId}</option>}
              {strategies.map((item) => <option key={item.strategy_id} value={item.strategy_id}>{item.name} · {item.status}</option>)}
            </select></label>
            {current && <span className="tag">{current.status}</span>}
          </div> : <p className="empty">{list ? (selectedId || '暂无策略。请先提交研发任务。') : '正在加载策略…'}</p>}
          <ErrorNotice error={list?.error} /><ErrorNotice error={detail?.error} />
          <RequestId id={detail?.id ?? list?.id ?? null} />
        </Panel>
        {current && <>
          <Promote key={'promote-' + current.strategy_id} api={api} keys={keys} strategy={current} onPromoted={(portfolioId, requestId) => {
            setStrategy((item) => item && { ...item, status: 'PAPER_ACTIVE' });
            setPromotion({ portfolioId, requestId });
            navigate('paper');
          }} />
          <BacktestForm key={'backtest-' + current.strategy_id} api={api} strategy={current} onReport={updateReport} />
          {current.latest_report
            ? <Diagnostics api={api} strategy={current} report={current.latest_report} />
            : <Panel title="回测诊断"><p className="empty">此策略暂无回测报告。</p></Panel>}
        </>}
      </div>}
      {mlVisited && <div hidden={page !== 'ml'}><Suspense fallback={<p className="muted" role="status">正在加载量化模型…</p>}><MLWorkbench api={api} keys={keys} demo={demo}
        onOpenPaper={(portfolioId, requestId, model) => {
          const { strategy_id, benchmark_symbol } = model;
          if (strategy_id) setMlBenchmarks((previous) => ({ ...previous, [strategy_id]: benchmark_symbol }));
          setPromotion({ portfolioId, requestId });
          navigate('paper');
        }} /></Suspense></div>}
      {page === 'paper' && <Paper api={api} keys={keys} selectedId={promotion?.portfolioId ?? ''} demo={demo} promotion={promotion} onResearch={openResearch}
        strategyBenchmarks={{ ...Object.fromEntries(strategies.map((item) => [item.strategy_id, item.benchmark_symbol])), ...mlBenchmarks }} />}
    </main>
  </div>;
}

function App() {
  const [demo, setDemo] = useState(false);
  return <Workbench key={String(demo)} demo={demo} setDemo={setDemo} />;
}

createRoot(document.getElementById('root')!).render(<App />);
