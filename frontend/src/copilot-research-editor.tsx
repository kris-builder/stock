import { useCallback, useState } from 'react';
import { ApiError } from './api';
import type { SymbolListing } from './copilot-contract';
import { useCopilotLoad } from './copilot-ui';
import { useWrite, type Props } from './copilot-research-common';
import {
  cutoff,
  label,
  limits,
  presets,
  shanghai,
  sources,
  type Budget,
  type Plan,
  type Security,
  type Task,
} from './copilot-research-model';

const web = 'public_web_search';
export type Follow = {
  id: string;
  section: string;
  selected: string;
  question: string;
  as_of: string;
  symbol: string;
};
type EditorProps = Props & {
  initial?: Plan;
  copy?: Plan;
  seed?: Security;
  follow?: Follow;
  cancel: () => void;
  duplicate: (p: Plan) => void;
};

function editable(p: Plan) {
  return {
    objective: p.objective,
    questions: p.questions,
    focus_areas: p.focus_areas,
    scope: p.scope,
    budget: p.effective_budget,
  };
}
function budgetText(b: Budget) {
  return Object.entries(b)
    .map(([key, v]) => label(key) + ' ' + v)
    .join(' · ');
}
function compareFields(p: ReturnType<typeof editable>) {
  return [
    p.objective,
    p.questions.join(' / '),
    p.focus_areas.join(' / '),
    p.scope.map((x) => label(x)).join(' / '),
    budgetText(p.budget),
  ];
}
export function Editor({ api, initial, seed, follow, copy, cancel, duplicate, open }: EditorProps) {
  const [plan, setPlan] = useState(initial);
  const [latest, setLatest] = useState<Plan>();
  const [selected, select] = useState<Security | undefined>(initial || copy || follow || seed);
  const [query, setQuery] = useState('');
  const [candidates, setCandidates] = useState<SymbolListing[]>();
  const search = useCallback((signal: AbortSignal) => api.search(query.trim(), signal), [api, query]);
  const results = useCopilotLoad(query.trim() && !selected && !candidates ? search : null, 180);
  const [inherit, setInherit] = useState(true);
  const [time, setTime] = useState(copy ? shanghai(copy.as_of).replace(' ', 'T') : '');
  const [depth, setDepth] = useState(initial?.depth || copy?.depth || 'quick');
  const [fields, set] = useState<ReturnType<typeof editable>>(() =>
    initial
      ? editable(initial)
      : copy
        ? { ...editable(copy), scope: copy.scope.filter((s) => s !== web) }
        : {
            objective: '全面研究',
            questions: follow ? [follow.question] : presets.全面研究,
            focus_areas: [],
            scope: Object.keys(sources).filter((s) => s !== web),
            budget: {},
          },
  );
  const { run, busy, say, feedback } = useWrite();
  const dirty = !!plan && JSON.stringify(fields) !== JSON.stringify(editable(plan));
  const path = 'plans/' + encodeURIComponent(plan?.id || '');
  function adopt(p: Plan) {
    setPlan(p);
    set(editable(p));
    setLatest(undefined);
    say('');
  }
  function submit(action: 'save' | 'start' | 'rebase') {
    void run(async () => {
      if (!selected && !query.trim()) return say('请搜索并确认标的。');
      if (fields.focus_areas.some((s) => !s.trim())) return say('专项要求不能包含空行。');
      if (
        Object.entries(fields.budget).some(
          ([key, value]) =>
            value < 0 ||
            (key !== 'max_cost_usd' && !Number.isInteger(value)) ||
            (['max_steps', 'max_duration_seconds'].includes(key) && value === 0),
        )
      )
        return say('请检查预算，步数与时长需为正整数。');
      if (!fields.scope.length) return say('请至少勾选一种资料来源。');
      if (!fields.questions.length || fields.questions.some((q) => !q.trim()) || !fields.objective.trim())
        return say('请填写研究方向与问题。');
      if (follow && !inherit && !time) return say('请选择新截止时点。');
      try {
        if (!plan) {
          const body = {
            ...fields,
            symbol: selected?.symbol || query.trim(),
            depth,
            ...(time && (!follow || !inherit)
              ? { as_of: copy && time === shanghai(copy.as_of).replace(' ', 'T') ? copy.as_of : cutoff(time) }
              : {}),
          };
          const p = await api.writeResearch<Plan>(
            follow ? 'reports/' + encodeURIComponent(follow.id) + '/continue' : 'plans',
            body,
          );
          open({ plan: p.id });
          return;
        }
        let current = plan;
        if (dirty || action === 'rebase') {
          const base = action === 'rebase' ? latest! : plan;
          if (Object.entries(fields.budget).some(([k, v]) => v > base.effective_budget[k]))
            return say('预算不能提高，请降低上限或另存为新草案。');
          current = await api.writeResearch<Plan>(path, { ...fields, expected_version: base.version }, 'PATCH');
          adopt(current);
        }
        if (action === 'start') {
          const task = await api.writeResearch<Task>(path + '/start', { expected_version: current.version });
          open({ task: task.task_id });
        } else say('已保存草案 v' + current.version);
      } catch (e) {
        if (e instanceof ApiError && e.body.code === 'AMBIGUOUS_SYMBOL' && Array.isArray(e.details.candidates)) {
          setCandidates(e.details.candidates);
          select(undefined);
          say('匹配到多个标的，请选择确认。');
          return;
        }
        if (e instanceof ApiError && e.body.code === 'VERSION_CONFLICT') {
          setLatest(await api.research<Plan>(path));
          return;
        }
        throw e;
      }
    });
  }
  const local = compareFields(fields),
    remote = latest && compareFields(editable(latest));
  return (
    <fieldset disabled={busy} className="cp-paper cp-stack">
      <div className="cp-section-head">
        <h2>
          {plan ? '确认研究计划 · v' + plan.version : follow ? '章节续研' : copy ? '另存草案' : '制定研究计划'}
        </h2>
        <span className="cp-meta">保存草案后，需单独确认启动</span>
      </div>
      {follow && (
        <div className="sr-note">
          父报告 {follow.id} · {follow.section}
          <p>{follow.selected}</p>
          <div className="cp-actions">
            <button aria-pressed={inherit} onClick={() => setInherit(true)}>
              沿用父报告截止时点
            </button>
            <button aria-pressed={!inherit} onClick={() => setInherit(false)}>
              更新到新时点
            </button>
          </div>
        </div>
      )}
      <div className="sr-pair">
        <div>
          <h3>研究标的</h3>
          {selected ? (
            <div className="cp-actions">
              已选 {[selected.name, selected.symbol].filter(Boolean).join(' ')}
              {!plan && !follow && (
                <button
                  onClick={() => {
                    select(undefined);
                    setQuery('');
                  }}
                >
                  更换标的
                </button>
              )}
            </div>
          ) : (
            <>
              <input
                aria-label="证券代码或名称"
                placeholder="搜索 A 股代码或名称"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setCandidates(undefined);
                }}
              />
              {results?.error && <p>检索失败，请重新输入。</p>}
              {results?.data && !results.data.items.length && <p>未找到标的，请更换名称或代码。</p>}
              {(candidates ?? results?.data?.items)?.map((x) => (
                <button
                  key={x.symbol}
                  disabled={x.asset_type !== 'stock'}
                  onClick={() => {
                    select(x);
                    setCandidates(undefined);
                    say('');
                  }}
                >
                  {x.name} {x.symbol} · {x.asset_type === 'stock' ? 'A 股' : 'ETF · 首版仅支持 A 股个股研究'}
                </button>
              ))}
            </>
          )}
        </div>
        <div>
          <h3>研究截止时点 · 上海时间</h3>
          {plan || (follow && inherit) ? (
            shanghai(plan?.as_of ?? follow?.as_of)
          ) : (
            <>
              <input
                aria-label="研究截止时点"
                type="datetime-local"
                step="1"
                value={time}
                onChange={(e) => setTime(e.target.value)}
              />
              <small>{follow ? '请选择新的时间' : '留空采用生成草案时的时间'}</small>
            </>
          )}
        </div>
      </div>
      <div className="cp-actions">
        <h3>研究方向</h3>
        {Object.entries(presets).map(([objective, questions]) => (
          <button
            key={objective}
            aria-pressed={fields.objective === objective}
            onClick={() => set({ ...fields, objective, questions })}
          >
            {objective}
          </button>
        ))}
      </div>
      <input
        aria-label="研究目标"
        value={fields.objective}
        onChange={(e) => set({ ...fields, objective: e.target.value })}
      />
      <div>
        <h3>待核查问题</h3>
        {fields.questions.map((q, i) => (
          <div key={i} className="sr-question">
            <textarea
              rows={2}
              maxLength={1000}
              aria-label={'问题 ' + (i + 1)}
              value={q}
              onChange={(e) =>
                set({ ...fields, questions: fields.questions.map((v, j) => (i === j ? e.target.value : v)) })
              }
            />
            <button
              aria-label={'删除问题 ' + (i + 1)}
              onClick={() => set({ ...fields, questions: fields.questions.filter((_, j) => j !== i) })}
            >
              删除
            </button>
          </div>
        ))}
        <button onClick={() => set({ ...fields, questions: [...fields.questions, ''] })}>＋ 添加问题</button>
      </div>
      <label>
        专项要求（可选，每行一项）
        <textarea
          rows={2}
          value={fields.focus_areas.join('\n')}
          onChange={(e) => set({ ...fields, focus_areas: e.target.value ? e.target.value.split('\n') : [] })}
        />
      </label>
      <div>
        <h3>资料范围</h3>
        <div className="cp-actions">
          {Object.entries(sources).map(([s, title]) => (
            <label key={s}>
              <input
                type="checkbox"
                checked={fields.scope.includes(s)}
                value={s}
                onChange={(e) =>
                  set({
                    ...fields,
                    scope: e.target.checked ? [...fields.scope, s] : fields.scope.filter((x) => x !== s),
                  })
                }
              />{' '}
              {title}
            </label>
          ))}
        </div>
        {plan?.scope.includes(web) && (
          <p className="sr-alert">此草案已授权公开网页搜索，请确认。撤销授权须先保存修改。</p>
        )}
        {fields.scope.includes(web) && (
          <p>仅允许访问，不代表已查阅。需要联网时请在问题中明确写出“网页”或“公开搜索”。</p>
        )}
      </div>
      <div className="cp-actions">
        <h3>研究预算</h3>
        {plan
          ? label(depth)
          : ['quick', 'deep', 'custom'].map((d) => (
              <button
                key={d}
                aria-pressed={depth === d}
                onClick={() => {
                  setDepth(d);
                  set({ ...fields, budget: {} });
                }}
              >
                {label(d)}
              </button>
            ))}
      </div>
      {plan && (
        <div className="sr-note">
          生效上限 · {budgetText(plan.effective_budget)}
          <p>{plan.pricing}</p>
        </div>
      )}
      <details open={depth === 'custom'}>
        <summary>调整六项上限{plan ? '（仅可调低）' : '（留空使用服务端默认值）'}</summary>
        <div className="sr-pair">
          {Object.entries(limits).map(([k, title]) => (
            <label key={k}>
              {title}
              <input
                type="number"
                min={['max_steps', 'max_duration_seconds'].includes(k) ? 1 : 0}
                max={plan?.effective_budget[k]}
                step={k === 'max_cost_usd' ? 'any' : 1}
                value={fields.budget[k] ?? ''}
                onChange={(e) => {
                  const budget = { ...fields.budget };
                  if (e.target.value === '') delete budget[k];
                  else budget[k] = Number(e.target.value);
                  set({ ...fields, budget });
                }}
              />
            </label>
          ))}
        </div>
      </details>
      <p className="cp-meta">本地规则规划免费，外部检索与向量费用按上限封顶，启动前无法精确预估。</p>
      {latest && remote && (
        <div className="sr-alert">
          <h3>草案已更新，请核对差异 · 服务端最新 v{latest.version}</h3>
          {['研究目标', '问题', '专项要求', '资料范围', '预算'].map(
            (title, i) =>
              local[i] !== remote[i] && (
                <div key={title}>
                  <strong>{title}</strong>
                  <p>本地修改 · {local[i]}</p>
                  <p>
                    服务端最新 v{latest.version} · {remote[i]}
                  </p>
                </div>
              ),
          )}
          <button onClick={() => adopt(latest)}>采用服务端最新</button>
          <button onClick={() => submit('rebase')}>基于最新版本重新保存</button>
        </div>
      )}
      {feedback}
      <div className="cp-actions">
        {plan ? (
          <>
            <button className="cp-primary" disabled={!!latest} onClick={() => submit('start')}>
              确认并启动研究
            </button>
            <button disabled={!!latest || !dirty} onClick={() => submit('save')}>
              保存修改
            </button>
            <button onClick={() => duplicate({ ...plan, ...fields, effective_budget: fields.budget })}>
              另存为新草案
            </button>
            {dirty && <small>启动前会先保存修改</small>}
          </>
        ) : (
          <button className="cp-primary" onClick={() => submit('save')}>
            {follow ? '生成续研草案' : '生成草案'}
          </button>
        )}
        <button onClick={cancel}>取消编辑</button>
      </div>
    </fieldset>
  );
}
