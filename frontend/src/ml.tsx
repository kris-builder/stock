import { useEffect, useState } from 'react';
import type { Api, createIdempotencyKeys } from './api';
import { Chart } from './charts';
import type {
  CreateMLModelRequest, MLModelDetail, MLModelStatus, MLModelSummary, MLModelType, MLWindowMode,
} from './contract';
import { formatDrawdown, formatInteger, formatPercent, formatRatio } from './format';
import { DecimalValue, ErrorNotice, Metric, Panel, RequestId, Table, useTask } from './ui';
import { etfs } from './universe';

type Keys = ReturnType<typeof createIdempotencyKeys>;
type OpenPaper = (portfolioId: string, requestId: string | null, model: MLModelDetail) => void;

const modelTypes: Record<MLModelType, string> = {
  ridge: 'Ridge 线性基准',
  lightgbm: 'LightGBM 树模型',
};
const statusLabels: Record<MLModelStatus, string> = {
  TRAINED: '已训练', VERIFIED: '门禁通过', GATE_FAILED: '门禁未通过', PAPER_ACTIVE: '模拟盘已激活',
};
const icDecayWarningThreshold = 0.05;

function StatusBadge({ status }: { status: MLModelStatus }) {
  return <span className="tag" data-status={status} title={status}>{statusLabels[status]}</span>;
}

export async function submitMlTraining(api: Api, keys: Keys, fields: FormData) {
  const field = (name: string) => String(fields.get(name) ?? '');
  const topK = Number(field('top_k'));
  const body: CreateMLModelRequest = {
    name: field('name').trim(), model_type: field('model_type') as MLModelType,
    universe: [...new Set(fields.getAll('universe').map(String))],
    benchmark_symbol: field('benchmark_symbol').trim().toUpperCase(),
    start_date: field('start_date'), end_date: field('end_date'),
    window_mode: field('window_mode') as MLWindowMode, train_window_days: Number(field('train_window_days')),
    horizon_days: Number(field('horizon_days')), retrain_every_days: Number(field('retrain_every_days')),
    top_k: topK, max_weight: field('max_weight'),
  };
  if (!body.name) throw new Error('请输入模型名称。');
  if (body.universe.length < 3) throw new Error('请至少选择 3 只不同的 ETF。');
  if (body.start_date >= body.end_date) throw new Error('结束日期必须晚于开始日期。');
  if (topK > body.universe.length) throw new Error('入选数量不能超过已选 ETF 数量。');
  if (Number(body.max_weight) <= 0) throw new Error('单标权重上限必须大于 0。');

  const scope = 'train-ml';
  const result = await api.trainMlModel(body, keys.for(scope, body));
  keys.complete(scope, body);
  return result;
}

function TrainingForm({ api, keys, demo, onTrained }: {
  api: Api; keys: Keys; demo: boolean; onTrained: (model: MLModelDetail) => void;
}) {
  const task = useTask();
  return <Panel title="训练配置">
    <form onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      void task.run(async (track) => {
        const { data, requestId } = await submitMlTraining(api, keys, fields);
        onTrained(data);
        track(requestId);
      });
    }}>
      <fieldset className="stack" disabled={task.busy}>
        <div className="ml-fields">
          <label>模型名称<input name="name" required defaultValue={demo ? 'ETF 滚动模型' : ''} /></label>
          <label>模型类型<select name="model_type">{Object.entries(modelTypes).map(([value, label]) =>
            <option key={value} value={value}>{label}</option>)}</select></label>
          <label>基准代码<select name="benchmark_symbol">{etfs.map(([symbol, name]) =>
            <option key={symbol} value={symbol}>{symbol} · {name}</option>)}</select></label>
          <label>开始日期<input name="start_date" type="date" required defaultValue={demo ? '2024-01-02' : ''} /></label>
          <label>结束日期<input name="end_date" type="date" required defaultValue={demo ? '2026-09-24' : ''} /></label>
        </div>
        <fieldset className="universe">
          <legend>ETF 标的池（至少 3 只）</legend>
          {etfs.map(([symbol, name]) => <label key={symbol} className="choice">
            <input name="universe" type="checkbox" value={symbol} defaultChecked={demo} /> {name} · {symbol}
          </label>)}
        </fieldset>
        <div className="ml-fields">
          <label>窗口模式<select name="window_mode"><option value="expanding">扩展窗口</option>
            <option value="rolling">滚动窗口</option></select></label>
          <label>训练窗口（交易日）<input name="train_window_days" type="number" min="40" max="500" defaultValue="120" required /></label>
          <label>持有期（交易日）<input name="horizon_days" type="number" min="1" max="20" defaultValue="5" required /></label>
          <label>重训间隔（交易日）<input name="retrain_every_days" type="number" min="5" max="60" defaultValue="20" required /></label>
          <label>入选数量<input name="top_k" type="number" min="1" max={etfs.length} defaultValue="2" required /></label>
          <label>单标权重上限<input name="max_weight" type="number" min="0" max="1" step="any" defaultValue="0.40" required /></label>
        </div>
        <button className="button primary" type="submit">{task.busy ? '训练中…' : '训练滚动模型'}</button>
      </fieldset>
    </form>
    <ErrorNotice error={task.error} /><RequestId id={task.requestId} />
  </Panel>;
}

export function MLModelList({ items, selectedId, onSelect }: {
  items: MLModelSummary[]; selectedId: string; onSelect: (id: string) => void;
}) {
  return <Table headers={['模型', '类型', '状态', '样本外年化收益', '样本外 RankIC']} empty="暂无模型。可先提交训练。"
    rows={items.map((item) => ({
      id: item.model_id,
      cells: [
        <button type="button" className="source-link" aria-pressed={item.model_id === selectedId}
          onClick={() => onSelect(item.model_id)}>{item.name}</button>,
        modelTypes[item.model_type], <StatusBadge status={item.status} />,
        formatPercent(item.oos_summary.annualized_return), formatRatio(item.oos_rank_ic_mean),
      ],
    }))} />;
}

export function MLModelReport({ model }: { model: MLModelDetail }) {
  const { oos_summary: summary, diagnostics } = model;
  const performance = [
    ['样本外总收益', formatPercent(summary.total_return)], ['样本外年化收益', formatPercent(summary.annualized_return)],
    ['夏普比率', formatRatio(summary.sharpe_ratio)], ['最大回撤', formatDrawdown(summary.max_drawdown)],
  ];
  const prediction = [
    ['样本外 RankIC', diagnostics.oos_rank_ic_mean], ['样本外 RankICIR', diagnostics.oos_rank_icir],
    ['样本外 IC', diagnostics.oos_ic_mean], ['样本外 ICIR', diagnostics.oos_icir],
  ] as const;
  return <>
    <Panel title={model.name} beside={<StatusBadge status={model.status} />}>
      <p className="muted inner">{modelTypes[model.model_type]}</p>
      <div className="metrics-grid">{performance.map(([label, value]) => <Metric key={label} label={label} value={value} />)}</div>
    </Panel>
    <Panel title="预测诊断">
      <div className="metrics-grid">
        {prediction.map(([label, raw]) => <Metric key={label} label={label}
          value={<DecimalValue raw={raw} formatted={formatRatio(raw)} />} />)}
        <Metric label="有效 IC 天数" value={formatInteger(diagnostics.valid_ic_days)} />
        <Metric label="重训次数" value={formatInteger(diagnostics.refit_count)} />
      </div>
      {diagnostics.ic_decay !== null && Number(diagnostics.ic_decay) >= icDecayWarningThreshold &&
        <p className="notice risk">样本外 IC 较样本内下降 {formatRatio(diagnostics.ic_decay)}，请关注过拟合风险。</p>}
    </Panel>
    <Panel title="样本外净值曲线">
      <Chart data={{ kind: 'nav', points: model.equity_curve, benchmark: model.benchmark_symbol }} label="样本外权益与基准曲线" />
    </Panel>
    <Panel title="Top 驱动特征贡献榜">
      {diagnostics.top_features.length ? <ul className="ml-features">
        {diagnostics.top_features.map((feature) => {
          const share = formatPercent(feature.importance, { signed: false });
          return <li key={feature.feature_name}>
            <span>{feature.label}</span><strong className="tabular-nums">{share}</strong>
            <div className="ml-feature-track" aria-hidden="true"><div style={{ width: share }} /></div>
          </li>;
        })}
      </ul> : <p className="empty">暂无特征贡献数据。</p>}
    </Panel>
  </>;
}

function ModelActions({ model, api, keys, onUpdate, onOpenPaper }: {
  model: MLModelDetail; api: Api; keys: Keys; onUpdate: (model: MLModelDetail) => void; onOpenPaper: OpenPaper;
}) {
  const task = useTask();
  const [promoted, setPromoted] = useState<{ id: string; requestId: string | null } | null>(null);
  const { model_id: id, status } = model;
  return <Panel title="稳健性门禁与模拟盘">
    {status === 'PAPER_ACTIVE' ? <div className="notice success" role="status">
      已晋升模拟盘 <button type="button" className="source-link" disabled={task.busy}
        onClick={() => void task.run(async () => {
          if (promoted) {
            onOpenPaper(promoted.id, promoted.requestId, model);
            return;
          }
          const { data, requestId } = await api.portfolios();
          const account = data.items.find((item) => item.strategy_id === model.strategy_id && item.version_id === model.version_id);
          if (!account) throw new Error('未找到该模型对应的模拟盘账户。');
          onOpenPaper(account.portfolio_id, requestId, model);
        })}>查看模拟盘</button>
    </div> : <form onSubmit={(event) => {
      event.preventDefault();
      const body = { initial_cash: String(new FormData(event.currentTarget).get('initial_cash') ?? '') };
      void task.run(async (track) => {
        if (Number(body.initial_cash) <= 0) throw new Error('初始资金必须大于 0。');
        const scope = 'promote-ml-' + id;
        const { data, requestId } = await api.promoteMlModel(id, body, keys.for(scope, body));
        keys.complete(scope, body);
        onUpdate({ ...model, status: data.status, strategy_id: data.strategy_id, version_id: data.version_id });
        setPromoted({ id: data.portfolio_id, requestId });
        track(requestId);
      });
    }}>
      <fieldset className="form-row" disabled={task.busy}>
        <button type="button" className="button secondary" onClick={() => void task.run(async (track) => {
          const { data, requestId } = await api.evaluateMlModel(id);
          onUpdate(data);
          track(requestId);
        })}>运行稳健性门禁</button>
        <label>初始资金（元）<input name="initial_cash" type="number" min="0" step="any" defaultValue="100000.00"
          required disabled={status !== 'VERIFIED'} /></label>
        <button type="submit" className="button primary" disabled={status !== 'VERIFIED'}>一键晋升模拟盘</button>
      </fieldset>
    </form>}
    {!!model.gate?.reasons.length && <div className="notice risk"><ul>
      {model.gate.reasons.map((reason, index) => <li key={index}>{reason}</li>)}
    </ul></div>}
    <ErrorNotice error={task.error} /><RequestId id={task.requestId} />
  </Panel>;
}

export function MLWorkbench({ api, keys, demo, onOpenPaper }: { api: Api; keys: Keys; demo: boolean; onOpenPaper: OpenPaper }) {
  const [items, setItems] = useState<MLModelSummary[]>([]);
  const [models, setModels] = useState<Record<string, MLModelDetail>>({});
  const [selection, setSelection] = useState('');
  const [listError, setListError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [detailError, setDetailError] = useState<unknown>(null);
  const selectedId = selection || items[0]?.model_id || '';
  const model = models[selectedId];

  useEffect(() => {
    let current = true;
    api.mlModels().then(({ data }) => {
      if (current) setItems((previous) => [...previous, ...data.items.filter((item) =>
        !previous.some(({ model_id }) => model_id === item.model_id))]);
    }, (error) => { if (current) setListError(error); }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [api]);

  useEffect(() => {
    if (!selectedId || model) return;
    let current = true;
    setDetailError(null);
    api.mlModel(selectedId).then(({ data }) => {
      if (current) setModels((previous) => ({ ...previous, [selectedId]: data }));
    }, (error) => { if (current) setDetailError(error); });
    return () => { current = false; };
  }, [api, model, selectedId]);

  function update(data: MLModelDetail) {
    setModels((previous) => ({ ...previous, [data.model_id]: data }));
    const summary: MLModelSummary = { ...data, oos_rank_ic_mean: data.diagnostics.oos_rank_ic_mean,
      oos_rank_icir: data.diagnostics.oos_rank_icir };
    setItems((previous) => previous.some((item) => item.model_id === data.model_id)
      ? previous.map((item) => item.model_id === data.model_id ? summary : item) : [summary, ...previous]);
  }

  return <div className="stack">
    <TrainingForm api={api} keys={keys} demo={demo} onTrained={(data) => { update(data); setSelection(data.model_id); }} />
    <Panel title="模型列表">
      {loading && <p className="muted" role="status">正在加载模型…</p>}
      {(!loading || items.length > 0) && <MLModelList items={items} selectedId={selectedId} onSelect={setSelection} />}
      <ErrorNotice error={listError} />
    </Panel>
    {model && <>
      <MLModelReport model={model} />
      <ModelActions key={model.model_id} model={model} api={api} keys={keys} onUpdate={update} onOpenPaper={onOpenPaper} />
    </>}
    {!model && selectedId && !detailError && <p className="muted" role="status">正在加载模型详情…</p>}
    {!model && <ErrorNotice error={detailError} />}
  </div>;
}
