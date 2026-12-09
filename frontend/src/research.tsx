import { useEffect, useRef, useState } from 'react';
import type { Api } from './api';
import type { FactorCatalogItem, ResearchEvent, ResearchMemoryItem, ResearchRequest, StrategyItem } from './contract';
import { formatDrawdown, formatInteger, formatRatio, formatUsd } from './format';
import { DecimalValue, ErrorNotice, Metric, Panel, RequestId, useTask } from './ui';
import { etfs } from './universe';

const labels: Record<ResearchEvent['event'], string> = {
  node_started: '节点启动', tool_called: '工具调用', sandbox_result: '沙箱结果',
  backtest_completed: '回测完成', reflection_triggered: '触发反思',
  run_completed: '研发完成', run_failed: '研发失败',
};

export function buildPromptSuggestions(strategies: StrategyItem[], demo: boolean): string[] {
  const recent = [...strategies].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const failed = recent.find((strategy) => strategy.status === 'GATE_FAILED');
  const current = failed ?? recent.find((strategy) => strategy.status === 'PAPER_ACTIVE') ?? recent[0];
  const available = etfs.filter(([symbol]) => current?.universe.includes(symbol));
  const focus = available[0]?.[1] ?? etfs[0][1];
  const rotation = available.find(([symbol]) => symbol !== '518880.SH')?.[1] ?? etfs[0][1];
  return [
    failed ? `复盘「${failed.name}」，优化回撤和参数稳健性。`
      : current ? `复盘「${current.name}」，检查样本外表现。`
        : demo ? '复盘示例动量策略在不同市况中的表现。' : `评估${focus}的趋势信号与样本外回撤。`,
    `验证${rotation}与黄金 ETF 的跨资产动量轮动。`,
    `为${focus}验证波动率目标与双均线防守。`,
    '比较沪深 300、黄金与纳指 ETF 的对冲效果，先核对行情覆盖。',
  ];
}

export function FactorCatalog({ items }: { items: FactorCatalogItem[] }) {
  if (!items.length) return <p className="empty">当前分类暂无因子。</p>;
  return <ul className="feature-grid">{items.map((factor) => <li className="feature-card" key={factor.family + '/' + factor.name}>
    <div className="timeline-heading"><strong>{factor.name}</strong><span className="tag">{factor.family}</span></div>
    <p>{factor.description}</p>
    <code className="factor-formula">{factor.formula}</code>
    <p className="muted">默认窗口 <DecimalValue raw={factor.default_window} formatted={formatInteger(factor.default_window)} />
      {' · 最少预热 '}<DecimalValue raw={factor.min_warmup_days} formatted={formatInteger(factor.min_warmup_days, ' 日')} /></p>
  </li>)}</ul>;
}

export function MemoryPool({ items, onPromptChange, busy }: {
  items: ResearchMemoryItem[]; onPromptChange: (prompt: string) => void; busy?: boolean;
}) {
  if (!items.length) return <p className="empty">暂无已保存的研发经验。</p>;
  return <ul className="feature-grid">{items.map((item) => <li className="feature-card" key={item.memory_id}>
    <div className="timeline-heading"><strong>{item.hypothesis}</strong>{item.is_sota && <span className="tag positive">SOTA</span>}</div>
    <p>{item.concise_knowledge}</p>
    <p className="muted">OOS 夏普 <DecimalValue raw={item.metrics_vector.oos_sharpe} formatted={formatRatio(item.metrics_vector.oos_sharpe)} />
      {' · 最大回撤 '}<DecimalValue raw={item.metrics_vector.max_drawdown} formatted={formatDrawdown(item.metrics_vector.max_drawdown)} /></p>
    <button className="button secondary" type="button" disabled={busy}
      onClick={() => onPromptChange(item.concise_knowledge)}>参考此经验</button>
  </li>)}</ul>;
}

function ResearchReferences({ api, busy, onUseMemory }: { api: Api; busy: boolean; onUseMemory: (knowledge: string) => void }) {
  const [family, setFamily] = useState<FactorCatalogItem['family'] | undefined>();
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catalog, setCatalog] = useState<{ items: FactorCatalogItem[]; requestId: string | null } | null>(null);
  const [memory, setMemory] = useState<{ items: ResearchMemoryItem[]; requestId: string | null } | null>(null);
  const [catalogError, setCatalogError] = useState<unknown>(null);
  const [memoryError, setMemoryError] = useState<unknown>(null);

  useEffect(() => {
    if (!catalogOpen) return;
    let current = true;
    setCatalog(null);
    setCatalogError(null);
    api.factorsCatalog(family).then(({ data, requestId }) => { if (current) setCatalog({ items: data.items, requestId }); },
      (error: unknown) => { if (current) setCatalogError(error); });
    return () => { current = false; };
  }, [api, catalogOpen, family]);

  useEffect(() => {
    if (busy) return;
    let current = true;
    setMemoryError(null);
    api.researchMemory().then(({ data, requestId }) => { if (current) setMemory({ items: data.items, requestId }); },
      (error: unknown) => { if (current) setMemoryError(error); });
    return () => { current = false; };
  }, [api, busy]);

  return <>
    <details className="panel feature-details" onToggle={(event) => setCatalogOpen(event.currentTarget.open)}>
      <summary>安全因子库 (quant_factors)</summary>
      <div className="stack">
        <label className="inline-field">因子分类<select value={family ?? ''} onChange={(event) => {
          const value = event.target.value;
          setFamily(value === 'kbar' || value === 'rolling' ? value : undefined);
        }}>
          <option value="">全部</option><option value="kbar">K 线 (kbar)</option><option value="rolling">滚动 (rolling)</option>
        </select></label>
        {catalog && <FactorCatalog items={catalog.items} />}
        {!catalog && !catalogError && <p className="empty" role="status">正在加载因子目录…</p>}
        <ErrorNotice error={catalogError} />
        <RequestId id={catalog?.requestId ?? null} />
      </div>
    </details>
    <Panel title="跨轮研究记忆池 (RD-Agent)">
      {memory && <MemoryPool items={memory.items} onPromptChange={onUseMemory} busy={busy} />}
      {!memory && !memoryError && <p className="empty" role="status">正在加载研发经验…</p>}
      <ErrorNotice error={memoryError} />
      <RequestId id={memory?.requestId ?? null} />
    </Panel>
  </>;
}

export function Research({ api, demo, strategies, prompt, onPromptChange: setPrompt, onComplete }: {
  api: Api; demo: boolean; strategies: StrategyItem[]; prompt: string; onPromptChange: (prompt: string) => void;
  onComplete: (strategyId: string | null) => void;
}) {
  const task = useTask();
  const [events, setEvents] = useState<ResearchEvent[]>([]);
  const [runInfo, setRunInfo] = useState<{ id: string; status: string; requestId: string | null } | null>(null);
  const [strategyId, setStrategyId] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const latest = events.at(-1);
  const complete = latest?.event === 'run_completed';

  useEffect(() => () => controller.current?.abort(), []);

  return <div className="stack">
    <div className="research-grid">
      <Panel title="策略研发">
        <form onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const input: ResearchRequest = {
            prompt: String(form.get('prompt')).trim(), universe: form.getAll('universe').map(String),
            max_iterations: Number(form.get('iterations')) as ResearchRequest['max_iterations'],
          };
          const model = String(form.get('model_profile')).trim();
          if (model) input.model_profile = model;
          void task.run(async (track) => {
            if (!input.prompt || !input.universe.length) throw new Error('请填写策略想法并选择至少一个 ETF。');
            const abort = new AbortController();
            controller.current = abort;
            setEvents([]);
            setRunInfo(null);
            setStrategyId(null);
            try {
              const { data: run, requestId } = await api.research(input);
              if (abort.signal.aborted) return;
              setRunInfo({ id: run.run_id, status: run.status, requestId });
              const stream = await api.stream(run.run_id, (event) => {
                setEvents((events) => [...events, event]);
                if (event.event === 'node_started') {
                  setRunInfo((info) => info && { ...info, status: 'RUNNING' });
                }
                if (event.event === 'backtest_completed' || event.event === 'run_completed') {
                  const id = event.data.payload.strategy_id;
                  if (typeof id === 'string' && id) setStrategyId(id);
                }
              }, abort.signal);
              track(stream.requestId);
            } finally {
              controller.current = null;
            }
          });
        }}>
          <fieldset className="stack" disabled={task.busy}>
            <div className="pills prompt-suggestions" role="group" aria-label="研究建议">
              {buildPromptSuggestions(strategies, demo).map((suggestion) =>
                <button key={suggestion} type="button" onClick={() => setPrompt(suggestion)}>{suggestion}</button>)}
            </div>
            <label>策略想法<textarea name="prompt" rows={5} required placeholder="描述要验证的信号、持仓规则和换仓周期"
              value={prompt} onChange={(event) => setPrompt(event.target.value)} /></label>
            <fieldset className="universe"><legend>ETF 标的池</legend>
              {etfs.map(([symbol, name], index) => <label className="choice" key={symbol}>
                <input type="checkbox" name="universe" value={symbol} defaultChecked={index === 0} /> {name} <code>{symbol}</code>
              </label>)}
            </fieldset>
            <div className="form-row">
              <label>最大轮次<select name="iterations" defaultValue={demo ? 2 : 3}><option>1</option><option>2</option><option>3</option></select></label>
              <label>模型配置<input name="model_profile" placeholder="默认模型" /></label>
            </div>
            <button className="button primary" type="submit">{task.busy ? '研发进行中…' : '启动研发'}</button>
          </fieldset>
        </form>
        {runInfo && <div className="note muted"><code>{runInfo.id}</code> · {latest?.event === 'run_failed' ? '研发失败' : complete ? '研发完成' : runInfo.status}
          <RequestId id={runInfo.requestId} /></div>}
        <ErrorNotice error={task.error} />
      </Panel>
      <Panel title="LangGraph 节点轨迹" beside={task.busy && <span className="tag positive">接收中</span>}>
        <div className="metrics-grid research-metrics">
          <Metric label="输入 Token" value={<DecimalValue raw={latest?.data.token_usage.prompt_tokens} formatted={formatInteger(latest?.data.token_usage.prompt_tokens)} />} />
          <Metric label="输出 Token" value={<DecimalValue raw={latest?.data.token_usage.completion_tokens} formatted={formatInteger(latest?.data.token_usage.completion_tokens)} />} />
          <Metric label="总 Token" value={<DecimalValue raw={latest?.data.token_usage.total_tokens} formatted={formatInteger(latest?.data.token_usage.total_tokens)} />} />
          <Metric label="估算成本 (USD)" value={<DecimalValue raw={latest?.data.estimated_cost_usd} formatted={formatUsd(latest?.data.estimated_cost_usd)} />} />
        </div>
        {events.length === 0 && <p className="empty">启动研发后，节点进度与成本将实时显示。</p>}
        <ol className="timeline" aria-live="polite">
          {events.map(({ event, data }) => <li key={data.event_id} className={event === 'run_failed' ? 'failed' : ''}>
            <div className="timeline-heading"><b>{data.node}</b><span className="tag">{labels[event]}</span></div>
            <p>{data.summary}</p>
            <small>第 <DecimalValue raw={data.iteration} formatted={formatInteger(data.iteration)} /> 轮 · <time dateTime={data.timestamp}>{data.timestamp}</time>
              {' · '}<DecimalValue raw={data.token_usage.total_tokens} formatted={formatInteger(data.token_usage.total_tokens)} /> Token
              {' · '}<DecimalValue raw={data.estimated_cost_usd} formatted={formatUsd(data.estimated_cost_usd)} /></small>
          </li>)}
        </ol>
        {complete && <button className="button secondary" type="button" onClick={() => onComplete(strategyId)}>查看策略诊断</button>}
        <RequestId id={task.requestId} />
      </Panel>
    </div>
    <ResearchReferences api={api} busy={task.busy} onUseMemory={(knowledge) =>
      setPrompt([prompt.trim(), '历史研发经验：' + knowledge].filter(Boolean).join('\n\n'))} />
  </div>;
}
