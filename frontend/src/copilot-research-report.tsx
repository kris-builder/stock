import { WatchPanel, Updates } from './copilot-personal';
import { useEffect, useState } from 'react';
import { RESEARCH_DISCLAIMER } from './copilot-ui';
import { researchUrl, useRequest, useWrite, type Props } from './copilot-research-common';
import {
  branches,
  compareReports,
  external,
  facts,
  followQuestion,
  gapText,
  label,
  sections,
  shanghai,
  type Evidence,
  type Report,
} from './copilot-research-model';
import type { Follow } from './copilot-research-editor';

export function Stamp({ report: r }: { report: Report }) {
  return (
    <p className="cp-meta">
      研究截止 {shanghai(r.as_of)} · 报告生成 {shanghai(r.created_at)}（上海时间）
    </p>
  );
}
function Lines({ items, empty = '本版未提供' }: { items?: string[]; empty?: string }) {
  return items?.length ? (
    <ul>
      {items.map((v, i) => (
        <li key={i}>{v}</li>
      ))}
    </ul>
  ) : (
    <p className="cp-meta">{empty}</p>
  );
}
function Reference({ api, r, e }: Pick<Props, 'api'> & { r: Report; e: Evidence }) {
  const c = e.cell,
    url = external(e.source_url);
  const { busy, run, say, feedback } = useWrite();
  async function download() {
    try {
      const blob = await api.archive(r.id, e.document_id!);
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = r.symbol + '-归档原件.pdf';
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    } catch {
      say('归档原件不可用，请稍后重试或查阅原始来源。');
    }
  }
  return (
    <article id={'ref-' + e.evidence_id}>
      <h3>
        {r.evidence_refs.indexOf(e) + 1}.{' '}
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer">
            {e.title} ↗
          </a>
        ) : (
          e.title
        )}
      </h3>
      <p>
        {e.source_url?.startsWith('/api/copilot/market/bars/')
          ? '站内行情凭证 · 只读'
          : label(e.source_category, '公开资料')}
        {e.published_at && (
          <>
            {' '}
            · 发布{' '}
            {e.published_precision === 'date_only'
              ? shanghai(e.published_at).slice(0, 10) + '（仅精确到日）'
              : shanghai(e.published_at)}
          </>
        )}
        {e.retrieved_at && <> · 获取 {shanghai(e.retrieved_at)}</>}
      </p>
      <p>
        {e.report_period && '报告期 ' + e.report_period + ' '}
        {c?.header_page && '表头第 ' + c.header_page + ' 页 '}
        {e.page_number != null && '物理第 ' + e.page_number + ' 页 '}
        {e.paragraph_index != null && '段落 ' + e.paragraph_index}
      </p>
      {c && (
        <div className="sr-note">
          <strong>
            {c.table} · {c.row}
          </strong>
          <p>
            {c.columns[0]}（本期） {c.current} {c.unit}
          </p>
          <p>
            {c.columns[1]}（上期） {c.prior} {c.unit}
          </p>
          {e.document_id && (
            <button disabled={busy} onClick={() => run(download)}>
              下载归档 PDF 原件
            </button>
          )}
          {feedback}
        </div>
      )}
    </article>
  );
}
function Comparison({ parent, current }: { parent: Report; current: Report }) {
  const diff = compareReports(parent, current);
  return (
    <div className="sr-note">
      {(!parent.scope || !current.scope) && (
        <p className="cp-meta">报告未附完整授权清单，来源范围按已记录的问题授权和证据类别核对。</p>
      )}
      {diff.different && <p className="sr-alert">两版截止时点、报告期间或来源口径存在差异，请分别核对。</p>}
      <h3>结论变化 · 可比原值</h3>
      <Lines items={diff.changes} empty="未发现可对齐的原值变化" />
      <h3>来源更新</h3>
      <Lines items={diff.sources} empty="未发现已配对来源变化" />
      {diff.left.length + diff.right.length > 0 && (
        <div className="sr-pair">
          <div>
            父版未配对原文
            <Lines items={diff.left} />
          </div>
          <div>
            本版未配对原文
            <Lines items={diff.right} />
          </div>
        </div>
      )}
      <h3>逐问题对照</h3>
      <Lines items={diff.questions} />
    </div>
  );
}
export function Reader({
  api,
  open,
  id,
  section,
  follow,
}: Props & { id: string; section?: string; follow: (v: Follow) => void }) {
  const { data: r, feedback } = useRequest<Report>(api, 'reports/' + encodeURIComponent(id));
  const parent = useRequest<Report>(
    api,
    r?.parent_report_id ? 'reports/' + encodeURIComponent(r.parent_report_id) : undefined,
  );
  const related = useRequest<{ items: Report[] }>(
    api,
    r ? 'reports?symbol=' + encodeURIComponent(r.symbol) + '&limit=100' : undefined,
  );
  const [copied, setCopied] = useState<{ key: string; message: string }>();
  useEffect(() => {
    if (r && section && Object.hasOwn(sections, section))
      document.getElementById(section)?.scrollIntoView?.();
  }, [r, section]);
  if (!r) return feedback;
  const all = facts(r);
  function start(key: string, selected: string, ref?: Evidence, question?: string) {
    follow({
      id,
      symbol: r!.symbol,
      section: sections[key],
      selected,
      as_of: r!.as_of,
      question: followQuestion(r!, ref, question),
    });
  }
  function head(key: string) {
    const target = { report: id, section: key };
    return (
      <div className="cp-section-head">
        <h2>{sections[key]}</h2>
        <div className="cp-actions">
          <button
            onClick={async () => {
              const url = location.origin + researchUrl(target);
              try {
                await navigator.clipboard.writeText(url);
                setCopied({ key, message: '已复制 ' + sections[key] });
              } catch {
                setCopied({ key, message: url });
              }
            }}
          >
            复制本章节稳定链接
          </button>
          <button
            onClick={() => {
              const q = key === 'gaps' ? r!.questions.find((q) => q.status !== 'answered') : r!.questions[0];
              const ref =
                key === 'questions' || key === 'gaps' ? undefined : r!.evidence_refs.find((e) => e.cell);
              start(key, ref?.title ?? q?.question ?? sections[key], ref, q?.question);
            }}
          >
            基于此章节继续研究
          </button>
        </div>
        {copied?.key === key && <small role="status">{copied.message}</small>}
      </div>
    );
  }
  function anchor(eid: string) {
    const index = r!.evidence_refs.findIndex((x) => x.evidence_id === eid);
    return (
      index >= 0 && (
        <button key={eid} onClick={() => document.getElementById('ref-' + eid)?.scrollIntoView?.()}>
          来源 {index + 1} ↓
        </button>
      )
    );
  }
  return (
    <>
      <section className="cp-paper cp-brief">
        <h2>
          {r.symbol} · {label(r.delivery_status)}
        </h2>
        <Stamp report={r} />
        <WatchPanel api={api} report={r} />
        <p>结束原因 · {label(r.stop_reason)}</p>
        <div className="cp-actions">
          {Object.entries(sections)
            .filter(([key]) => key !== 'hypothesis_updates' || r.hypothesis_updates?.length)
            .map(([key, title]) => (
              <button
                key={key}
                aria-pressed={key === section}
                onClick={() => open({ report: id, section: key })}
              >
                {title}
              </button>
            ))}
        </div>
      </section>
      <section className="cp-paper" id="summary">
        {head('summary')}
        <p>{r.summary}</p>
      </section>
      {!!r.hypothesis_updates?.length && (
        <section className="cp-paper" id="hypothesis_updates">
          {head('hypothesis_updates')}
          <Updates items={r.hypothesis_updates} />
          {[...new Set(r.hypothesis_updates.flatMap((u) => u.evidence_ids ?? []))].map((eid) => (
            <div key={eid}>{anchor(eid)}</div>
          ))}
        </section>
      )}
      <section className="cp-paper" id="key_findings">
        {head('key_findings')}
        {all.map((f, i) => (
          <article key={i}>
            <p>{f.fact}</p>
            {anchor(f.evidence_id)}
            <button
              onClick={() =>
                start(
                  'key_findings',
                  f.fact,
                  r.evidence_refs.find((e) => e.evidence_id === f.evidence_id),
                  r.questions.find((q) => q.evidence_ids?.includes(f.evidence_id))?.question,
                )
              }
            >
              追查此事实
            </button>
            {f.excerpt && <blockquote>{f.excerpt}</blockquote>}
            {!!f.inputs?.length && (
              <details>
                <summary>财务计算输入</summary>
                {f.inputs.map((x, j) => (
                  <div key={j}>
                    <p>
                      报告期 {x.period} · 观察 {shanghai(x.observed_at)}{' '}
                      {x.valuation_date && '估值日 ' + x.valuation_date}
                    </p>
                    {Object.entries(x.values).map(([k, v]) => (
                      <p key={k}>
                        {label(k)} {v}
                      </p>
                    ))}
                  </div>
                ))}
              </details>
            )}
          </article>
        ))}
        <div className="sr-pair">
          <div>
            <h3>解释</h3>
            <Lines items={r.interpretations} />
          </div>
          <div>
            <h3>待验证假设</h3>
            <Lines items={r.hypotheses} />
          </div>
        </div>
      </section>
      <section className="cp-paper" id="questions">
        {head('questions')}
        {r.questions.map((q, i) => (
          <article
            key={i}
            className={q.status === 'conflicted' || q.crosscheck === 'conflicted' ? 'sr-alert' : ''}
          >
            <h3>{q.question}</h3>
            <p>
              {label(q.status)} · 交叉核验 {label(q.crosscheck)}
            </p>
            {q.evidence_ids?.map(anchor)}
            {q.status !== 'answered' && (
              <button onClick={() => start('questions', q.question, undefined, q.question)}>
                追查此问题
              </button>
            )}
          </article>
        ))}
      </section>
      <section className="cp-paper" id="gaps">
        {head('gaps')}
        <Lines
          items={[...(r.gaps ?? []), ...(r.unavailable_sources ?? [])].map(gapText)}
          empty="未列出缺口"
        />
      </section>
      <section className="cp-paper" id="evidence_refs">
        {head('evidence_refs')}
        {r.evidence_refs.map((e) => (
          <Reference key={e.evidence_id} api={api} r={r} e={e} />
        ))}
      </section>
      <section className="cp-paper">
        <h2>版本对照</h2>
        {parent.feedback}
        {parent.data && (
          <>
            <button onClick={() => open({ report: parent.data!.id })}>查看父报告</button>
            <Stamp report={parent.data} />
            <Comparison current={r} parent={parent.data} />
          </>
        )}
        {related.feedback}
        {related.data &&
          branches(r, related.data.items).map((x) => (
            <article key={x.id}>
              <button onClick={() => open({ report: x.id })}>
                {x.parent_report_id === id ? '查看子报告' : '查看同源分支'}
              </button>
              <Stamp report={x} />
            </article>
          ))}
        {related.data?.items.length === 100 && <p>仅基于最近 100 份同标的报告匹配，不代表完整版本树</p>}
      </section>
      <p className="cp-disclaimer">{RESEARCH_DISCLAIMER}</p>
    </>
  );
}
