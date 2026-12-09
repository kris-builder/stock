import { useEffect, useRef, useState } from 'react';
import type { Api, createIdempotencyKeys } from './api';
import type { EvidenceRecord, LatestOverlayResponse, RiskDebateEvent, RiskDebateRequest, RiskDebateRun, RiskOverlay } from './contract';
import { formatInteger, formatPercent, formatUsd } from './format';
import { DecimalValue, ErrorNotice, Panel, RequestId, useTask } from './ui';
import { etfs } from './universe';

const roleLabels: Record<string, string> = {
  QuantFactorAnalyst: '量化因子官',
  MacroSentimentAnalyst: '宏观情绪官',
  AnnouncementRiskAnalyst: '公告排雷官',
  ChiefRiskOfficer: '首席风控官',
};

const eventLabels: Record<RiskDebateEvent['event'], string> = {
  expert_started: '开始分析', evidence_fetched: '取得引证', expert_opinion: '专家观点',
  overlay_decided: '确定叠加建议', debate_completed: '辩论完成', debate_failed: '辩论失败',
};

const statusLabels: Record<RiskDebateRun['status'], string> = {
  PENDING: '等待开始', RUNNING: '辩论进行中', COMPLETED: '辩论完成', FAILED: '辩论失败',
};

function isOverlay(value: unknown, debateId: string): value is RiskOverlay {
  if (!value || typeof value !== 'object') return false;
  const fields = value as Record<string, unknown>;
  return fields.debate_id === debateId &&
    ['overlay_id', 'as_of_date', 'exposure_scale', 'rationale', 'created_at', 'expires_at']
      .every((field) => typeof fields[field] === 'string') &&
    Array.isArray(fields.evidence_ids) && fields.evidence_ids.every((id) => typeof id === 'string') &&
    !!fields.symbol_caps && typeof fields.symbol_caps === 'object' && !Array.isArray(fields.symbol_caps) &&
    Object.values(fields.symbol_caps).every((cap) => typeof cap === 'string');
}

function sourceUrl(value: EvidenceRecord['url']) {
  if (!value) return;
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href;
  } catch {
    return undefined;
  }
}

function EvidenceCards({ evidence }: { evidence: EvidenceRecord[] }) {
  if (!evidence.length) return <p className="muted">暂无可核对的引证。</p>;
  return <ul className="feature-grid">{evidence.map((record) => {
    const url = sourceUrl(record.url);
    return <li key={record.evidence_id} className="feature-card">
      <details className="feature-details" id={'risk-evidence-' + record.evidence_id}>
        <summary>{record.title} <span className="tag">{record.source}</span></summary>
        <div className="stack">
          <p>{record.summary}</p>
          <p className="muted">发布日期 <time dateTime={record.published_at}>{record.published_at}</time></p>
          {record.symbols.length > 0 && <p className="muted">相关标的 {record.symbols.join('、')}</p>}
          {url && <a className="source-link" href={url} target="_blank" rel="noopener noreferrer">查看原文</a>}
        </div>
      </details>
    </li>;
  })}</ul>;
}

export function RiskOverlayCard({ result }: { result: LatestOverlayResponse }) {
  const { overlay, evidence } = result;
  if (!overlay) return <p className="empty">暂无有效风控叠加。</p>;
  return <div className="stack">
    <div className="timeline-heading"><strong>整体敞口 <DecimalValue raw={overlay.exposure_scale}
      formatted={formatPercent(overlay.exposure_scale, { signed: false })} /></strong>
      <span className="tag">{overlay.as_of_date}</span></div>
    <p>{overlay.rationale}</p>
    <div className="button-row">
      {Object.entries(overlay.symbol_caps).map(([symbol, cap]) => <span className="tag" key={symbol}>{symbol} 上限&nbsp;
        <DecimalValue raw={cap} formatted={formatPercent(cap, { signed: false })} /></span>)}
    </div>
    <p className="muted">有效期至 <time dateTime={overlay.expires_at}>{overlay.expires_at}</time></p>
    <EvidenceCards evidence={evidence} />
  </div>;
}

export function Risk({ api, keys, demo }: { api: Api; keys: ReturnType<typeof createIdempotencyKeys>; demo: boolean }) {
  const task = useTask();
  const [run, setRun] = useState<RiskDebateRun | null>(null);
  const [events, setEvents] = useState<RiskDebateEvent[]>([]);
  const [result, setResult] = useState<LatestOverlayResponse | null>(null);
  const [overlayError, setOverlayError] = useState<unknown>(null);
  const [overlayRequestId, setOverlayRequestId] = useState<string | null>(null);
  const streamController = useRef<AbortController | null>(null);
  const submitted = useRef(false);

  useEffect(() => {
    let current = true;
    api.latestRiskOverlay().then(({ data, requestId }) => {
      if (current && !submitted.current) {
        setResult(data);
        setOverlayRequestId(requestId);
      }
    }, (error: unknown) => { if (current && !submitted.current) setOverlayError(error); });
    return () => {
      current = false;
      streamController.current?.abort();
    };
  }, [api]);

  return <div className="stack">
    <Panel title="多专家风控辩论" beside={run && <span className="tag" role="status">{statusLabels[run.status]}</span>}>
      <form onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const body: RiskDebateRequest = { symbols: form.getAll('symbols').map(String), as_of_date: String(form.get('as_of_date')) };
        void task.run(async (track) => {
          if (!body.symbols.length || !body.as_of_date) throw new Error('请选择至少一个 ETF 和评估日期。');
          const controller = new AbortController();
          streamController.current = controller;
          submitted.current = true;
          setRun(null);
          setEvents([]);
          setResult(null);
          setOverlayError(null);
          setOverlayRequestId(null);
          const scope = 'risk/debates';
          try {
            const { data, requestId } = await api.startRiskDebate(body, keys.for(scope, body));
            if (controller.signal.aborted) return;
            setRun(data);
            track(requestId);
            if (data.overlay) setResult({ overlay: data.overlay, evidence: [] });
            let completed = false;
            const stream = await api.streamRiskDebate(data.debate_id, (event) => {
              setEvents((current) => [...current, event]);
              const status = event.event === 'debate_completed' ? 'COMPLETED'
                : event.event === 'debate_failed' ? 'FAILED' : 'RUNNING';
              if (event.event === 'overlay_decided' || event.event === 'debate_completed') {
                const overlay = event.data.payload.overlay ?? event.data.payload;
                if (isOverlay(overlay, data.debate_id)) setResult({ overlay, evidence: [] });
              }
              if (status === 'FAILED') setResult(null);
              setRun((current) => current && { ...current, status });
              completed = status === 'COMPLETED';
            }, controller.signal);
            if (controller.signal.aborted) return;
            keys.complete(scope, body);
            track(stream.requestId);
            if (completed) {
              try {
                const latest = await api.latestRiskOverlay({ symbol: body.symbols[0], as_of_date: body.as_of_date });
                if (controller.signal.aborted) return;
                setOverlayRequestId(latest.requestId);
                if (latest.data.overlay?.debate_id === data.debate_id) setResult(latest.data);
                else setOverlayError(new Error('最新叠加查询未返回本次辩论的叠加结果与引证。'));
              } catch (error) {
                if (!controller.signal.aborted) setOverlayError(error);
              }
            }
          } finally {
            streamController.current = null;
          }
        });
      }}>
        <fieldset className="stack" disabled={task.busy}>
          <fieldset className="universe"><legend>参与评估的 ETF</legend>
            {etfs.map(([symbol, name], index) => <label className="choice" key={symbol}>
              <input type="checkbox" name="symbols" value={symbol} defaultChecked={index === 0} /> {name} <code>{symbol}</code>
            </label>)}
          </fieldset>
          <div className="form-row">
            <label>评估日期<input name="as_of_date" type="date" required defaultValue={demo ? '2026-09-24' : ''} /></label>
            <button className="button primary" type="submit">{task.busy ? '评估中…' : '发起风控辩论'}</button>
          </div>
        </fieldset>
      </form>
      <ErrorNotice error={task.error} />
      <RequestId id={task.requestId} />
    </Panel>
    <Panel title="专家辩论时间线">
      {!events.length && <p className="empty">发起辩论后，此处会显示专家进度、引证和观点。</p>}
      <ol className="timeline" aria-live="polite">
        {events.map(({ event, data }) => <li key={data.event_id} className={event === 'debate_failed' ? 'failed' : ''}>
          <div className="timeline-heading"><b>{data.role === null ? '证据与系统' : (roleLabels[data.role] ?? data.role)}</b>
            <span className="tag">{eventLabels[event]}</span></div>
          <p>{data.summary}</p>
          <small><time dateTime={data.timestamp}>{data.timestamp}</time>
            {' · 输入 '}<DecimalValue raw={data.token_usage.prompt_tokens} formatted={formatInteger(data.token_usage.prompt_tokens)} />
            {' · 输出 '}<DecimalValue raw={data.token_usage.completion_tokens} formatted={formatInteger(data.token_usage.completion_tokens)} />
            {' · 共 '}<DecimalValue raw={data.token_usage.total_tokens} formatted={formatInteger(data.token_usage.total_tokens)} /> Token
            {' · '}<DecimalValue raw={data.estimated_cost_usd} formatted={formatUsd(data.estimated_cost_usd)} /></small>
          {data.evidence_ids.length > 0 && <small>引证 {data.evidence_ids.map((id) => {
            const record = result?.evidence.find((item) => item.evidence_id === id);
            return <span key={id}> {record ? <a className="source-link" href={'#risk-evidence-' + id}>{record.title}</a> : id}</span>;
          })}</small>}
        </li>)}
      </ol>
    </Panel>
    <Panel title="风控叠加与引证">
      {result && <RiskOverlayCard result={result} />}
      {!result && !overlayError && !task.error && <p className="empty" role="status">{task.busy ? '正在等待本次风控结果…'
        : run ? '本次辩论暂无可展示的风控叠加。' : '正在查询最新风控叠加…'}</p>}
      <ErrorNotice error={overlayError} />
      <RequestId id={overlayRequestId} />
    </Panel>
  </div>;
}
