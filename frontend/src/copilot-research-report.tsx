import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { WatchPanel } from './copilot-personal';
import { RESEARCH_DISCLAIMER } from './copilot-ui';
import { useRequest, useWrite, type Props } from './copilot-research-common';
import {
  external,
  facts,
  gapText,
  label,
  sections,
  shanghai,
  type CompareResult,
  type Evidence,
  type Report,
} from './copilot-research-model';

export function Stamp({ report: r }: { report: Report }) {
  return (
    <p className="cp-meta">
      研究截止 {shanghai(r.as_of)} · 报告生成 {shanghai(r.created_at)}（上海时间）
    </p>
  );
}

function Lines({ items, empty = '暂无' }: { items?: string[]; empty?: string }) {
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

function Reference({ api, r, e, index }: Pick<Props, 'api'> & { r: Report; e: Evidence; index: number }) {
  const c = e.cell;
  const url = external(e.source_url);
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
        {index + 1}.{' '}
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer">
            {e.title} ↗
          </a>
        ) : (
          e.title
        )}
      </h3>
      <p className="cp-meta">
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
      {(e.report_period || c?.header_page != null || e.page_number != null || e.paragraph_index != null) && (
        <p className="cp-meta">
          {e.report_period && '报告期 ' + e.report_period + ' '}
          {c?.header_page != null && '表头第 ' + c.header_page + ' 页 '}
          {e.page_number != null && '物理第 ' + e.page_number + ' 页 '}
          {e.paragraph_index != null && '段落 ' + e.paragraph_index}
        </p>
      )}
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
        </div>
      )}
      {e.document_id && (
        <div className="cp-actions">
          <button disabled={busy} onClick={() => run(download)}>
            下载归档 PDF 原件
          </button>
        </div>
      )}
      {feedback}
    </article>
  );
}

export function Reader({
  api,
  open,
  id,
  section,
  onChatWithReport,
}: Props & { id: string; section?: string; onChatWithReport?: (report: Report) => void }) {
  const { data: r, feedback } = useRequest<Report>(api, 'reports/' + encodeURIComponent(id));
  const history = useRequest<{ items: Report[] }>(
    api,
    r ? 'reports?symbol=' + encodeURIComponent(r.symbol) + '&limit=10' : undefined,
  );
  const compareAction = useWrite();
  const [comparison, setComparison] = useState<CompareResult | null>(null);

  useEffect(() => {
    setComparison(null);
  }, [id]);

  useEffect(() => {
    if (r && section && Object.hasOwn(sections, section)) {
      document.getElementById(section)?.scrollIntoView?.();
    }
  }, [r, section]);

  if (!r) return feedback;

  const allFacts = facts(r);
  const metricFacts = allFacts.filter((f) => {
    const ref = r.evidence_refs.find((e) => e.evidence_id === f.evidence_id);
    return Boolean(f.inputs?.length || ref?.cell);
  });
  const hasMarkdown = Boolean(r.markdown_report?.trim());
  const riskItems = [
    ...new Set([
      ...(r.gaps ?? []).map(gapText),
      ...(r.unavailable_sources ?? []).map(gapText),
      ...(r.open_questions ?? []),
      ...(r.hypotheses ?? []),
    ]),
  ];
  const otherReports = (history.data?.items ?? []).filter((item) => item.id !== r.id);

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

  async function runCompare() {
    const result = await api.writeResearch<CompareResult>(
      'reports/' + encodeURIComponent(id) + '/compare',
      {},
    );
    setComparison(result);
  }

  return (
    <>
      {/* 1. 一句话核心判断 + 操作入口 */}
      <section className="cp-paper cp-brief" id="summary">
        <div className="cp-section-head">
          <h2>
            {r.symbol} · {label(r.delivery_status)}
          </h2>
          {onChatWithReport && (
            <button className="cp-primary" onClick={() => onChatWithReport(r)}>
              带本报告回主对话继续聊
            </button>
          )}
        </div>
        <Stamp report={r} />
        <p>{r.summary}</p>
        {r.stop_reason && <p className="cp-meta">完成状态 · {label(r.stop_reason)}</p>}
        <WatchPanel api={api} report={r} />
      </section>

      {/* 2. 关键行情/财务硬指标卡（如有） */}
      {metricFacts.length > 0 && (
        <section className="cp-paper" id="key_findings">
          <h2>关键行情与财务指标</h2>
          {metricFacts.map((f, i) => (
            <article key={i}>
              <p>{f.fact}</p>
              {anchor(f.evidence_id)}
              {!!f.inputs?.length && (
                <details>
                  <summary>财务计算输入</summary>
                  {f.inputs.map((x, j) => (
                    <div key={j}>
                      <p className="cp-meta">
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
        </section>
      )}

      {/* 3. 高熵减研报正文（优先 Markdown，旧报告优雅降级） */}
      <section className="cp-paper" id={metricFacts.length ? 'report-body' : 'key_findings'}>
        <h2>研报正文</h2>
        {hasMarkdown ? (
          <div className="cp-stream-text cp-markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{r.markdown_report!}</ReactMarkdown>
          </div>
        ) : (
          <div className="cp-stack">
            {allFacts.length > 0 ? (
              allFacts.map((f, i) => (
                <article key={i}>
                  <p>{f.fact}</p>
                  {anchor(f.evidence_id)}
                  {f.excerpt && <blockquote>{f.excerpt}</blockquote>}
                </article>
              ))
            ) : (
              <p>{r.summary}</p>
            )}
            {!!r.interpretations?.length && (
              <div>
                <h3>核心解读</h3>
                <Lines items={r.interpretations} />
              </div>
            )}
            {!!r.questions?.length && (
              <div id="questions">
                <h3>逐问题核查</h3>
                {r.questions.map((q, i) => (
                  <article key={i} className={q.status === 'conflicted' ? 'sr-alert' : ''}>
                    <h3>{q.question}</h3>
                    <p className="cp-meta">
                      {label(q.status)}
                      {q.crosscheck && ' · 交叉核验 ' + label(q.crosscheck)}
                    </p>
                    {q.evidence_ids?.map(anchor)}
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      {/* 4. 关键风险与待核对点 */}
      <section className="cp-paper" id="gaps">
        <h2>关键风险与待核对点</h2>
        <Lines items={riskItems} empty="本版暂未列出额外缺口或风险项" />
      </section>

      {/* 5. 编号来源清单（含统一 PDF 归档原件下载） */}
      <section className="cp-paper" id="evidence_refs">
        <h2>编号来源清单（{r.evidence_refs.length}）</h2>
        {r.evidence_refs.length > 0 ? (
          r.evidence_refs.map((e, i) => <Reference key={e.evidence_id} api={api} r={r} e={e} index={i} />)
        ) : (
          <p className="cp-meta">本版未附来源记录</p>
        )}
      </section>

      {/* 历史报告与按需 AI 对比 */}
      <section className="cp-paper cp-stack">
        <div className="cp-section-head">
          <h2>历史版本与变化对比</h2>
          <button disabled={compareAction.busy} onClick={() => compareAction.run(runCompare)}>
            {compareAction.busy ? '正在对比…' : '让 AI 对比上一版变化'}
          </button>
        </div>
        {compareAction.feedback}
        {comparison && (
          <div className="sr-note cp-stack">
            <p>
              <strong>对比结论</strong>：{comparison.comparison_summary}
            </p>
            {comparison.has_previous && (
              <>
                {comparison.conclusion_changes.length > 0 && (
                  <div>
                    <h3>判断变化</h3>
                    <Lines items={comparison.conclusion_changes} />
                  </div>
                )}
                {comparison.metric_changes.length > 0 && (
                  <div>
                    <h3>关键数字与证据变化</h3>
                    <Lines items={comparison.metric_changes} />
                  </div>
                )}
                {comparison.new_sources.length > 0 && (
                  <div>
                    <h3>新增参考来源</h3>
                    <ul>
                      {comparison.new_sources.map((s, i) => {
                        const href = external(s.source_url);
                        return (
                          <li key={i}>
                            {href ? (
                              <a href={href} target="_blank" rel="noopener noreferrer">
                                {s.title || href} ↗
                              </a>
                            ) : (
                              s.title
                            )}
                            {s.published_at && <span className="cp-meta"> · {shanghai(s.published_at)}</span>}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}
                {comparison.previous_report_id && (
                  <div>
                    <button onClick={() => open({ report: comparison.previous_report_id! })}>
                      查看上一版报告
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        )}
        {history.feedback}
        {otherReports.length > 0 ? (
          <div>
            <h3>该标的历史报告</h3>
            {otherReports.map((item) => (
              <article key={item.id}>
                <div className="cp-section-head">
                  <strong>
                    {shanghai(item.created_at)} · {label(item.delivery_status)}
                  </strong>
                  <button onClick={() => open({ report: item.id })}>阅读此版本</button>
                </div>
                <p className="cp-meta">{item.summary}</p>
              </article>
            ))}
          </div>
        ) : (
          history.data && <p className="cp-meta">暂无该标的更早历史报告。</p>
        )}
      </section>

      <p className="cp-disclaimer">{RESEARCH_DISCLAIMER}</p>
    </>
  );
}
