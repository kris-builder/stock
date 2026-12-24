import { useState } from 'react';
import { ApiError } from './api';
import type { ResearchCard } from './copilot-contract';
import { useWrite, type Props } from './copilot-research-common';
import { label, limits, sections, shanghai, sources } from './copilot-research-model';

export function ongoing(c: ResearchCard) {
  return c.status === 'pending' || c.status === 'running';
}
export function mergeResearchCards(cards: ResearchCard[]) {
  const byTask = new Map<string, ResearchCard>();
  for (const item of cards) {
    const key = item.task_id ?? item.plan_id ?? item.report_id;
    if (!key) continue;
    const old = byTask.get(key);
    if (old && !ongoing(old) && ongoing(item)) continue;
    byTask.set(key, { ...old, ...item });
  }
  return [...byTask.values()];
}

export function ResearchPanel({
  api,
  open,
  card,
  update,
}: Props & {
  card: ResearchCard;
  update: (card: ResearchCard) => void;
}) {
  const { run, busy, feedback, say } = useWrite();
  const [stale, setStale] = useState(false);
  const { task_id: task, plan_id: plan, report_id: report } = card;
  const draft = Boolean(plan && !task);
  async function start() {
    try {
      const result = await api.writeResearch<{ task_id: string }>('plans/' + encodeURIComponent(plan!) + '/start', {
        expected_version: card.version,
      });
      update({ task_id: result.task_id, status: 'pending', symbol: card.symbol });
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 409 || e.body.code !== 'VERSION_CONFLICT') throw e;
      setStale(true);
      say('方案已更新，请前往编辑页重新确认。');
    }
  }
  async function cancel() {
    const result = await api.writeResearch<ResearchCard & { result_ref_json?: { report_id?: string } }>(
      'tasks/' + encodeURIComponent(task!) + '/cancel',
      {},
    );
    update({
      ...card,
      status: result.status ?? card.status,
      stage: result.stage ?? card.stage,
      report_id: result.report_id ?? result.result_ref_json?.report_id ?? card.report_id,
      cancel_requested_at: result.cancel_requested_at,
    });
  }
  return (
    <section className="cp-paper cp-brief" aria-label="个股研究">
      <strong>
        {card.symbol} ·{' '}
        {draft
          ? '方案待确认'
          : ongoing(card) && card.cancel_requested_at
            ? '正在停止中'
            : label(card.status, report ? '研究报告' : '研究任务')}
      </strong>
      {task && (
        <p className="cp-meta">
          任务 {task} {label(card.stop_reason || card.stage, '')}
        </p>
      )}
      {card.as_of && <p className="cp-meta">资料截止 {shanghai(card.as_of)}（上海）</p>}
      {card.summary && <p>{card.summary}</p>}
      {draft && (
        <>
          <p>
            版本 {card.version} · {card.questions?.join('；')}
          </p>
          <p>来源 {card.scope?.map((k) => sources[k]).join('、')}</p>
          <p>
            预算{' '}
            {Object.entries(card.effective_budget ?? {})
              .map(([k, v]) => limits[k] + ' ' + v)
              .join(' · ')}
          </p>
        </>
      )}
      <div className="cp-actions">
        {draft && (
          <>
            <button className="cp-button" disabled={busy || stale} onClick={() => run(start)}>
              确认并启动
            </button>
            <button className="cp-button" onClick={() => open({ plan })}>
              前往编辑
            </button>
          </>
        )}
        {task && (
          <button className="cp-button" onClick={() => open({ task })}>
            查看进度
          </button>
        )}
        {task && ongoing(card) && (
          <button className="cp-button" disabled={busy || !!card.cancel_requested_at} onClick={() => run(cancel)}>
            停止研究
          </button>
        )}
        {report && (
          <button className="cp-button" onClick={() => open({ report, section: card.section })}>
            {card.section ? '打开' + sections[card.section] : '打开报告'}
          </button>
        )}
      </div>
      {feedback}
    </section>
  );
}
