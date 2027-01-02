import { ApiError } from './api';
import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { CopilotApi } from './copilot-api';
import type { Monitor } from './copilot-research-monitor';
import type { Target } from './copilot-research-common';
import { mergeResearchCards, ongoing, ResearchPanel } from './copilot-research-card';
import type { ChatEvent, EodBrief, ResearchCard, HistoryMessage } from './copilot-contract';
import { Change, Citations, errorMessage, MarketTime, RESEARCH_DISCLAIMER, sourceLabel, useCopilotLoad } from './copilot-ui';
import { formatPrice, formatRatio } from './format';

const MAX_QUEUED_MESSAGES = 5;
const BUSY_RETRY_MS = [150, 300];
type ActiveChat = { controller: AbortController; runId?: string; stopping: boolean };

type ToolStart = Extract<ChatEvent, { event: 'tool_start' }>['data'];
type ToolEnd = Extract<ChatEvent, { event: 'tool_end' }>['data'];
type AnswerCard = Extract<ChatEvent, { event: 'card' }>['data'];
type Completion = Extract<ChatEvent, { event: 'done' }>['data'];

interface Turn {
  id: number;
  restored?: boolean;
  sessionTurn?: string;
  question: string;
  text: string;
  replaced: boolean;
  tools: Record<string, { label?: string; result?: ToolEnd }>;
  card?: AnswerCard;
  done?: Completion;
  error?: string;
}

function applyEvent(turn: Turn, event: ChatEvent): Turn {
  switch (event.event) {
    case 'agent_start':
      return {...turn,sessionTurn:event.data.run_id};
    case 'tool_start': {
      const { tool_call_id: key, label }: ToolStart = event.data;
      return { ...turn, tools: { ...turn.tools, [key]: { ...turn.tools[key], label } } };
    }
    case 'tool_end': {
      const { tool_call_id: key } = event.data;
      return { ...turn, tools: { ...turn.tools, [key]: { ...turn.tools[key], result: event.data } } };
    }
    case 'token':
      return turn.replaced ? turn : { ...turn, text: turn.text + event.data.delta };
    case 'replace':
      return { ...turn, text: event.data.content, replaced: true, card: undefined };
    case 'card':
      return { ...turn, card: event.data };
    case 'done':
      return { ...turn, done: event.data };
  }
}

function EodCard({ brief, failed, retry, openWatchlist, openStock }: {
  brief?: EodBrief; failed: boolean; retry: () => void; openWatchlist: () => void; openStock: () => void;
}) {
  return <section className="cp-paper cp-brief" aria-labelledby="brief-title">
    <header className="cp-section-head">
      <div>
        <h2 id="brief-title">今日自选异动简报</h2>
        {brief && <p className="cp-meta">{brief.trade_date && <><MarketTime value={brief.trade_date} />交易日 · </>}
          {brief.watchlist_count} 只自选 · {brief.anomaly_count} 只异动</p>}
      </div>
      {brief && <span className="cp-meta">生成于 <MarketTime value={brief.generated_at} /></span>}
    </header>
    {failed ? <div className="cp-empty" role="status">
      <p>异动简报暂不可用。可先维护自选，稍后再试。</p>
      <div className="cp-actions">
        <button className="cp-button" onClick={openWatchlist}>管理自选</button>
        <button className="cp-button" onClick={retry}>重试简报</button>
      </div>
    </div> : !brief ? <div className="cp-empty" role="status">正在读取异动简报…</div>
      : brief.watchlist_count === 0 ? <div className="cp-empty">
        <p>加入关注的 A 股或 ETF，盘后在这里查看自选异动。</p>
        <button className="cp-button" onClick={openWatchlist}>添加自选</button>
        <button className="cp-button" onClick={openStock}>直接研究个股</button>
      </div> : brief.items.length === 0 ? <div className="cp-empty">
        {brief.trade_date ? '最近交易日暂无符合条件的自选异动。' : '自选行情暂未就绪，稍后可再查看简报。'}
      </div> : <ul className="cp-brief-list">{brief.items.map((item) =>
        <li key={item.symbol} className="cp-brief-item">
          <div className="cp-section-head">
            <h3>{item.name} <span className="cp-meta">{item.symbol}</span></h3>
            <strong><Change value={item.pct_chg} /></strong>
          </div>
          <div className="cp-actions">
            <span className="cp-meta">收盘 {formatPrice(item.close)} · 量比 {formatRatio(item.volume_ratio, ' 倍')}</span>
            {item.anomaly_tags.map((tag) => <span className="cp-badge cp-anomaly" key={tag}>{tag}</span>)}
          </div>
          <p>{item.attribution}</p>
          <Citations items={item.citations} />
        </li>)}</ul>}
    {brief && <p className="cp-disclaimer">{brief.disclaimer || RESEARCH_DISCLAIMER}</p>}
  </section>;
}

const toolStatus = { ok: '', error: '暂未获取', blocked: '已跳过重复查询' };

function cleanStepLabel(label?: string): string {
  if (!label) return '查阅公开资料';
  return label.replace(/^正在/, '').replace(/[.…]+$/, '').trim() || '查阅公开资料';
}

function TurnCard({ turn, busy, send, children }: { children?: React.ReactNode; turn: Turn; busy: boolean; send: (text: string) => void }) {
  const { card, done, error, question, text, tools } = turn;
  const waiting = !turn.restored && !done && !error;
  const active = Object.values(tools).filter((tool) => !tool.result && tool.label);
  const completed = Object.entries(tools).filter(([, tool]) => tool.result);
  return <li className="cp-turn">
    <p className="cp-question">{question}</p>
    <article className="cp-answer">
      {waiting && <div className="cp-progress" role="status">
        {active.length ? active.map((tool, i) => <span key={i}>{tool.label}</span>) : text || card ? '正在整理回答…' : '正在查找公开资料…'}
      </div>}
      {completed.length > 0 && <details className="cp-steps">
        <summary>已核对 {completed.length} 项公开资料</summary>
        <ul className="cp-steps-list" aria-label="查询来源">
          {completed.map(([key, { label, result }]) => result && <li key={key}>
            <span className="cp-step-mark" aria-hidden="true">{result.status === 'ok' ? '✓' : '·'}</span>
            <span>{result.source ? sourceLabel(result.source) : cleanStepLabel(label)}</span>
            {result.as_of && <span className="cp-meta"> · <MarketTime value={result.as_of} /></span>}
            {toolStatus[result.status] && <span className="cp-meta"> · {toolStatus[result.status]}</span>}
          </li>)}
        </ul>
      </details>}
      {text && <div className="cp-stream-text cp-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
      </div>}
      {children}
      {card && <>
        {card.citations?.length > 0 && <Citations items={card.citations.map(ref =>
          ref.source_url.startsWith('/api/copilot/market/bars/')
            ? { ...ref, source_url: window.location.origin + ref.source_url }
            : ref
        )} />}
        {!!card.follow_ups?.length && <div className="cp-actions" aria-label="继续追问">
          {card.follow_ups.map((prompt, i) => <button key={i} className="cp-chip" disabled={busy} onClick={() => send(prompt)}>
            {prompt}
          </button>)}
        </div>}
      </>}
      {done && !done.evidence_count && !text && !card && <p>暂无足够的公开证据作答。</p>}
      {error && <p className="cp-error" role="alert">回答未完成。{error}</p>}
      {!waiting && <p className="cp-meta" role="status">
        {error ? '对话已中断' : done?.compliance_triggered ? '已按投研辅助要求调整表述' : '回答已完成'}
      </p>}
      {(card || done || error) && <footer className="cp-disclaimer">{RESEARCH_DISCLAIMER}
        {card?.disclaimer && card.disclaimer !== RESEARCH_DISCLAIMER && <span>{card.disclaimer}</span>}
      </footer>}
    </article>
  </li>;
}

export function ResearchPage({ api, active, briefRevision, openWatchlist, openStock, monitor, open, setChatTasks, pendingPrompt, onConsumePrompt }: {
  monitor: Monitor; open: (target?: Target) => void; setChatTasks: (ids: string[]) => void;
  api: CopilotApi; active: boolean; briefRevision: number; openWatchlist: () => void; openStock: () => void;
  pendingPrompt?: { id: number; text: string } | null; onConsumePrompt?: () => void;
}) {
  const [retry, setRetry] = useState(0);
  const requestKey = briefRevision + ':' + retry;
  const load = useCallback((signal: AbortSignal) => api.brief(signal), [api, requestKey]);
  const result = useCopilotLoad(active ? load : null);
  const [draft, setDraft] = useState('');
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const current = useRef<ActiveChat | null>(null);
  const queue = useRef<string[]>([]);
  const [queued, setQueued] = useState<string[]>([]);
  function changeQueue(messages: string[]) {
    queue.current = messages;
    setQueued(messages);
  }
  const sessionId = useRef<string | undefined>(undefined);
  const nextTurn = useRef(0);
  useEffect(() => () => current.current?.controller.abort(), []);
  useEffect(() => {
    if (!pendingPrompt || !active) return;
    setDraft(pendingPrompt.text);
    onConsumePrompt?.();
    composerRef.current?.focus();
  }, [pendingPrompt, active, onConsumePrompt]);

  const [updates, setUpdates] = useState<ResearchCard[]>([]);
  const [historyError, setHistoryError] = useState(false);
  const [revision, reload] = useState(0);
  const { watch, notices } = monitor;
  const [cursor,setCursor]=useState<number>()
  const [loading,setLoading]=useState(false)
  const [stopError,setStopError]=useState(false)
  const pages=useRef(new Map<number,HistoryMessage>())
  const restore = useCallback(
    async (signal: AbortSignal, initial: boolean,before?:number) => {
      try {
        const { items,next_before_seq } = await api.messages(sessionId.current ?? 'main',before?{limit:50,before_seq:before}:{}, signal);
        if (signal.aborted || !Array.isArray(items)) return;
        setHistoryError(false);
        const records = new Map<string, Turn>();
        const callbacks: ResearchCard[] = [];
        const height=document.documentElement.scrollHeight
        if(before || !pages.current.size)setCursor(next_before_seq)
        for (const row of items) pages.current.set(row.seq,row)
        if(before)requestAnimationFrame(()=>{
          const diff=document.documentElement.scrollHeight-height
          if(diff)window.scrollBy(0,diff)
        })
        for (const row of [...pages.current.values()].sort((a,b)=>a.seq-b.seq)) {
          if (row.turn_id.startsWith('research_callback:') && row.card?.research) {
            callbacks.push(row.card.research);
            continue;
          }
          const turn = records.get(row.turn_id) ?? {
            id: -row.seq,
            restored: true,
            sessionTurn: row.turn_id,
            question: '',
            text: '',
            tools: {},
            replaced: false,
          };
          if (row.entry_type === 'user_message') turn.question = row.content;
          else {
            turn.text = row.content;
            turn.card = row.card;
          }
          records.set(row.turn_id, turn);
        }
        const activeId = current.current ? nextTurn.current : undefined;
        const settled = new Set(items.filter(row => row.entry_type === 'assistant_final').map(row => row.turn_id));
        setTurns((prev) => {
          const existing = new Set(prev.map(turn => turn.sessionTurn));
          const additions = initial ? [...records.values()].filter(turn =>
            !existing.has(turn.sessionTurn) &&
            (before || !activeId || settled.has(turn.sessionTurn!))
          ) : [];
          const merged = prev.map(turn => {
            const restored = records.get(turn.sessionTurn ?? '');
            if (turn.card?.research?.plan_id && restored?.card?.research?.task_id) {
              return { ...turn, card: restored.card };
            }
            if (turn.restored && restored) {
              return { ...restored, id: turn.id, card: turn.card ?? restored.card };
            }
            return turn;
          });
          if (before) return [...additions, ...merged];
          const activeIndex = merged.findIndex(turn => turn.id === activeId);
          merged.splice(activeIndex < 0 ? merged.length : activeIndex, 0, ...additions);
          return merged;
        });
        setUpdates((prev) => mergeResearchCards([...prev, ...callbacks]));
      } catch {
        if (initial && !signal.aborted) setHistoryError(true);
      }
    },
    [api],
  );

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void restore(ctrl.signal, true);
    return () => ctrl.abort();
  }, [restore, revision, active]);

  useEffect(() => {
    if (!notices.length) return;
    const ctrl = new AbortController();
    void restore(ctrl.signal, false);
    return () => ctrl.abort();
  }, [restore, notices]);

  const cardsByTurn = turns.map((t) => t.card?.research?.items ?? (t.card?.research ? [t.card.research] : []));
  const localReport = (c: ResearchCard) => Boolean(c.section || (c.report_id && !c.task_id));
  const linked = cardsByTurn
    .flat()
    .filter((c) => !localReport(c))
    .concat(updates);
  const terminal = notices
    .filter((n) => linked.some((c) => c.task_id === n.task_id))
    .map(({ task_id, symbol, as_of, report_id, status, stage, stop_reason, source_count, cancel_requested_at }) => ({
      task_id,
      symbol,
      as_of,
      report_id,
      status,
      stage,
      stop_reason,
      source_count,
      cancel_requested_at,
    }));
  const cards = mergeResearchCards([...linked, ...terminal]);
  const taskIds = cards.flatMap((c) => (c.task_id ? [c.task_id] : [])).join(',');
  const watching = cards
    .filter(ongoing)
    .map((c) => c.task_id)
    .join(',');
  useEffect(() => {
    setChatTasks(taskIds ? taskIds.split(',') : []);
  }, [taskIds, setChatTasks]);
  useEffect(() => {
    if (watching) watch(watching.split(','));
  }, [watching, watch]);
  function cardKey(c?: ResearchCard) {
    if (!c) return undefined;
    return c.task_id ?? c.plan_id ?? (c.status === 'needs_confirmation' ? 'confirm:' + (c.symbol ?? '') : c.report_id);
  }
  function panels(index: number) {
    const lifecycle = cards.filter(
      (c) =>
        cardsByTurn.findIndex((items) =>
          items.some((x) => !localReport(x) && Boolean(cardKey(c)) && cardKey(x) === cardKey(c)),
        ) === index,
    );
    const reports = cardsByTurn[index]?.filter(localReport) ?? [];
    return [...lifecycle, ...reports].map((c) => (
      <ResearchPanel
        key={localReport(c) ? c.report_id + '/' + c.section : cardKey(c)}
        api={api}
        open={open}
        card={c}
        update={(next) => {
          const k = cardKey(c);
          if (c.status === 'needs_confirmation' || c.plan_id)
            setTurns((prev) =>
              prev.map((t) =>
                t.card && cardKey(t.card.research) === k
                  ? { ...t, card: { ...t.card, research: next } }
                  : t,
              ),
            );
          setUpdates((prev) => mergeResearchCards([...prev, next]));
          monitor.refresh();
        }}
      />
    ));
  }

  function stop(steer?: string) {
    const activeChat = current.current;
    if (!activeChat) return;
    changeQueue(steer ? [steer] : []);
    if (steer) setDraft('');
    if (activeChat.stopping) return;
    activeChat.stopping = true;
    setStopError(false);
    if (activeChat.runId) cancel(activeChat, activeChat.runId);
  }

  function cancel(chat: ActiveChat, runId: string) {
    void api.cancelChat(runId).catch(() => {
      if (current.current !== chat || chat.controller.signal.aborted) return;
      chat.stopping = false;
      setStopError(true);
    });
  }

  function send(message: string) {
    const question = message.trim();
    if (!question) return;
    if (current.current) {
      if (queue.current.length >= MAX_QUEUED_MESSAGES) return;
      changeQueue([...queue.current, question]);
    } else {
      void run(question);
    }
    setDraft('');
  }

  async function run(question: string) {
    const controller = new AbortController();
    const chat: ActiveChat = { controller, stopping: false };
    current.current = chat;
    const id = ++nextTurn.current;
    setTurns((items) => [...items, { id, question, text: '', replaced: false, tools: {} }]);
    setStopError(false);
    setBusy(true);
    const update = (change: (turn: Turn) => Turn) => {
      if (!controller.signal.aborted) setTurns((items) => items.map((turn) => (turn.id === id ? change(turn) : turn)));
    };
    try {
      for (let attempt = 0; !controller.signal.aborted; attempt++) {
        try {
          await api.chat(
            { message: question, symbol: null, session_id: sessionId.current },
            (event) => {
              if (event.event === 'agent_start') {
                sessionId.current = event.data.session_id;
                chat.runId = event.data.run_id;
                if (chat.stopping) cancel(chat, chat.runId);
              }
              update((turn) => applyEvent(turn, event));
            },
            controller.signal,
          );
          break;
        } catch (error) {
          const delay = BUSY_RETRY_MS[attempt];
          if (chat.runId || !delay || !(error instanceof ApiError) || error.status !== 409 ||
              !['SESSION_BUSY', 'RUN_IN_PROGRESS'].includes(error.body.code)) throw error;
          await new Promise(resolve => setTimeout(resolve, delay));
          if (chat.stopping) throw new Error('已停止生成');
        }
      }
    } catch (error) {
      update((turn) => ({ ...turn, error: chat.stopping ? '已停止生成' : errorMessage(error) }));
    } finally {
      current.current = null;
      if (!controller.signal.aborted) {
        const [next, ...rest] = queue.current;
        if (next) {
          changeQueue(rest);
          void run(next);
        } else setBusy(false);
      }
    }
  }

  const chips = [...new Set((result?.data?.prompt_chips ?? []).map((prompt) => prompt.trim()).filter(Boolean))].slice(
    0,
    5,
  );
  return (
    <div className="cp-stack">
      <EodCard
        brief={result?.data}
        failed={!!result?.error}
        retry={() => setRetry((n) => n + 1)}
        openWatchlist={openWatchlist}
        openStock={openStock}
      />
      <section className="cp-paper cp-conversation" aria-labelledby="conversation-title">
        <header className="cp-section-head">
          <h2 id="conversation-title">投研对话</h2>
        </header>
        {chips.length > 0 && (
          <div className="cp-actions cp-prompts" aria-label="快捷提问">
            {chips.map((prompt) => (
              <button className="cp-chip" key={prompt} disabled={busy} onClick={() => void send(prompt)}>
                {prompt}
              </button>
            ))}
          </div>
        )}
        {historyError && (
          <button className="cp-button" onClick={() => reload((n) => n + 1)}>
            重新读取历史
          </button>
        )}
        {cursor && <button className="cp-button" disabled={loading} onClick={()=>{
          setLoading(true)
          void restore(new AbortController().signal,true,cursor).finally(()=>setLoading(false))
        }}>加载更早对话</button>}
        {panels(-1)}
        {turns.length > 0 && (
          <ol className="cp-turns" aria-label="对话记录">
            {turns.map((turn, index) => (
              <TurnCard key={turn.id} turn={turn} busy={busy} send={send}>
                {panels(index)}
              </TurnCard>
            ))}
          </ol>
        )}
        <form
          className="cp-composer"
          onSubmit={(event) => {
            event.preventDefault();
            void send(draft);
          }}
        >
          <label htmlFor="copilot-question">向搭子提问</label>
          <textarea
            ref={composerRef}
            id="copilot-question"
            rows={2}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="例如：这家公司的最新财报有哪些值得关注的变化？"
          />
          {queued.length > 0 && <div className="cp-queue">
            <span>待发 {queued.length}/{MAX_QUEUED_MESSAGES}</span>
            {queued.map((message, index) => <div key={index}>
              <span>{message}</span>
              <button type="button" className="cp-chip" aria-label={`移除第${index + 1}条`}
                onClick={() => changeQueue(queue.current.filter((_, i) => i !== index))}>移除</button>
            </div>)}
          </div>}
          <div className="cp-actions">
            <button className="cp-button cp-primary" disabled={!draft.trim() || queued.length >= MAX_QUEUED_MESSAGES}>
              {busy ? '加入排队' : '发送'}
            </button>
            {busy && draft.trim() && <button className="cp-button" type="button"
              title="清空待发队列，优先发送当前消息" onClick={() => stop(draft.trim())}>打断并发送</button>}
            {busy && <button className="cp-button" type="button" onClick={() => stop()}>停止生成</button>}
          </div>
          {busy && stopError && <span role="alert">停止失败，请重试</span>}
        </form>
      </section>
    </div>
  );
}
