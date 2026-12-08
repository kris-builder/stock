import { useEffect, useRef, useState } from 'react';
import type { Api } from './api';
import type { ResearchEvent, ResearchRequest } from './contract';
import { ErrorNotice, Metric, Panel, RequestId, useTask } from './ui';
import { etfs } from './universe';

const labels: Record<ResearchEvent['event'], string> = {
  node_started: '节点启动', tool_called: '工具调用', sandbox_result: '沙箱结果',
  backtest_completed: '回测完成', reflection_triggered: '触发反思',
  run_completed: '研发完成', run_failed: '研发失败',
};

export function Research({ api, demo, onComplete }: {
  api: Api; demo: boolean; onComplete: (strategyId: string | null) => void;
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
            <label>策略想法<textarea name="prompt" rows={5} required placeholder="描述要验证的信号、持仓规则和换仓周期"
              defaultValue={demo ? '验证沪深 300 ETF 的动量轮动策略，并检查不同市况下的表现。' : ''} /></label>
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
          <Metric label="输入 Token" value={latest?.data.token_usage.prompt_tokens ?? '—'} />
          <Metric label="输出 Token" value={latest?.data.token_usage.completion_tokens ?? '—'} />
          <Metric label="总 Token" value={latest?.data.token_usage.total_tokens ?? '—'} />
          <Metric label="估算成本 (USD)" value={latest?.data.estimated_cost_usd ?? '—'} />
        </div>
        {events.length === 0 && <p className="empty">启动研发后，节点进度与成本将实时显示。</p>}
        <ol className="timeline" aria-live="polite">
          {events.map(({ event, data }) => <li key={data.event_id} className={event === 'run_failed' ? 'failed' : ''}>
            <div className="timeline-heading"><b>{data.node}</b><span className="tag">{labels[event]}</span></div>
            <p>{data.summary}</p>
            <small>第 {data.iteration} 轮 · <time dateTime={data.timestamp}>{data.timestamp}</time> · {data.token_usage.total_tokens} Token · USD {data.estimated_cost_usd}</small>
          </li>)}
        </ol>
        {complete && <button className="button secondary" type="button" onClick={() => onComplete(strategyId)}>查看策略诊断</button>}
        <RequestId id={task.requestId} />
      </Panel>
    </div>
  </div>;
}
