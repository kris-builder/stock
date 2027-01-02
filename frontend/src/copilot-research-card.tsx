import type { ResearchCard } from './copilot-contract';
import { useWrite, type Props } from './copilot-research-common';
import { defaultScope, label, sections, shanghai, sources } from './copilot-research-model';

export function ongoing(c: ResearchCard) {
  return c.status === 'pending' || c.status === 'running';
}
export function mergeResearchCards(cards: ResearchCard[]) {
  const byTask = new Map<string, ResearchCard>();
  for (const item of cards) {
    const key = item.task_id ?? item.plan_id ?? item.report_id ?? (item.status === 'needs_confirmation' ? 'confirm:' + item.symbol : undefined);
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
  const { run, busy, feedback } = useWrite();
  const { task_id: task, report_id: report } = card;
  const needsConfirm = card.status === 'needs_confirmation' && !task;

  async function start() {
    const result = await api.writeResearch<{ task_id: string; status?: string }>('start', {
      symbol: card.symbol,
      depth: card.depth || 'quick',
      questions: card.questions?.length ? card.questions : undefined,
      scope: card.scope?.length ? card.scope : defaultScope,
    });
    update({
      task_id: result.task_id,
      status: result.status || 'pending',
      symbol: card.symbol,
      depth: card.depth,
    });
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
        {needsConfirm
          ? '待确认启动'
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
      {needsConfirm && (
        <>
          {card.questions?.length ? <p>问题：{card.questions.join('；')}</p> : null}
          {card.scope?.length ? (
            <p className="cp-meta">来源：{card.scope.map((k) => sources[k] ?? k).join('、')}</p>
          ) : null}
        </>
      )}
      <div className="cp-actions">
        {needsConfirm && (
          <button className="cp-button cp-primary" disabled={busy} onClick={() => run(start)}>
            确认并启动
          </button>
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
            {card.section ? '打开' + (sections[card.section] ?? card.section) : '打开报告'}
          </button>
        )}
      </div>
      {feedback}
    </section>
  );
}
