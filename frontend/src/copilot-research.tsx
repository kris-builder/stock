import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { CopilotApi } from './copilot-api';
import type { ChatEvent, EodBrief } from './copilot-contract';
import { Change, Citations, errorMessage, MarketTime, RESEARCH_DISCLAIMER, sourceLabel, useCopilotLoad } from './copilot-ui';
import { formatPrice, formatRatio } from './format';

type ToolStart = Extract<ChatEvent, { event: 'tool_start' }>['data'];
type ToolEnd = Extract<ChatEvent, { event: 'tool_end' }>['data'];
type AnswerCard = Extract<ChatEvent, { event: 'card' }>['data'];
type Completion = Extract<ChatEvent, { event: 'done' }>['data'];

interface Turn {
  id: number;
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
      return turn;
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

function TurnCard({ turn, busy, send }: { turn: Turn; busy: boolean; send: (text: string) => void }) {
  const { card, done, error, question, text, tools } = turn;
  const waiting = !done && !error;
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
      {card && <>
        {card.citations.length > 0 && <Citations items={card.citations} />}
        {card.follow_ups.length > 0 && <div className="cp-actions" aria-label="继续追问">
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

export function ResearchPage({ api, active, briefRevision, openWatchlist, openStock }: {
  api: CopilotApi; active: boolean; briefRevision: number; openWatchlist: () => void; openStock: () => void;
}) {
  const [retry, setRetry] = useState(0);
  const requestKey = briefRevision + ':' + retry;
  const load = useCallback((signal: AbortSignal) => api.brief(signal), [api, requestKey]);
  const result = useCopilotLoad(active ? load : null);
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const current = useRef<AbortController | null>(null);
  const sessionId = useRef<string | undefined>(undefined);
  const nextTurn = useRef(0);
  useEffect(() => () => current.current?.abort(), []);

  async function send(message: string) {
    const question = message.trim();
    if (!question || current.current) return;
    const controller = new AbortController();
    current.current = controller;
    const id = ++nextTurn.current;
    setTurns((items) => [...items, { id, question, text: '', replaced: false, tools: {} }]);
    setDraft('');
    setBusy(true);
    const update = (change: (turn: Turn) => Turn) => {
      if (!controller.signal.aborted) setTurns((items) => items.map((turn) => turn.id === id ? change(turn) : turn));
    };
    try {
      await api.chat({ message: question, symbol: null, session_id: sessionId.current }, (event) => {
        if (event.event === 'agent_start') sessionId.current = event.data.session_id;
        update((turn) => applyEvent(turn, event));
      }, controller.signal);
    } catch (error) {
      update((turn) => ({ ...turn, error: errorMessage(error) }));
    } finally {
      current.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const chips = [...new Set((result?.data?.prompt_chips ?? []).map((prompt) => prompt.trim()).filter(Boolean))].slice(0, 5);
  return <div className="cp-stack">
    <EodCard brief={result?.data} failed={!!result?.error} retry={() => setRetry((n) => n + 1)} openWatchlist={openWatchlist} openStock={openStock} />
    <section className="cp-paper cp-conversation" aria-labelledby="conversation-title">
      <header className="cp-section-head"><h2 id="conversation-title">投研对话</h2></header>
      {chips.length > 0 && <div className="cp-actions cp-prompts" aria-label="快捷提问">
        {chips.map((prompt) => <button className="cp-chip" key={prompt} disabled={busy} onClick={() => void send(prompt)}>{prompt}</button>)}
      </div>}
      {turns.length > 0 && <ol className="cp-turns" aria-label="对话记录">
        {turns.map((turn) => <TurnCard key={turn.id} turn={turn} busy={busy} send={send} />)}
      </ol>}
      <form className="cp-composer" onSubmit={(event) => { event.preventDefault(); void send(draft); }}>
        <label htmlFor="copilot-question">向搭子提问</label>
        <textarea id="copilot-question" rows={2} value={draft} onChange={(event) => setDraft(event.target.value)}
          placeholder="例如：这家公司的最新财报有哪些值得关注的变化？" />
        <button className="cp-button cp-primary" disabled={busy || !draft.trim()}>{busy ? '回答中…' : '发送'}</button>
      </form>
    </section>
  </div>;
}
