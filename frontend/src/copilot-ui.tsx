import { useEffect, useState } from 'react';
import type { Citation } from './copilot-contract';
import { formatPercent } from './format';
import { DecimalValue } from './ui';

export const RESEARCH_DISCLAIMER = '仅供个人投研辅助，不构成任何买卖建议或收益承诺。';

const chinaTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

export function MarketTime({ value }: { value: string }) {
  const date = new Date(value);
  const label = value.includes('T') && Number.isFinite(date.valueOf()) ? chinaTime.format(date) : value;
  return <time dateTime={value}>{label}</time>;
}

const sources: Record<string, string> = {
  redis_cache: '行情缓存', postgresql_cache: '历史数据', postgres_cache: '历史数据',
  catalog_cache: '标的目录', akshare_financial_abstract: 'AKShare 财务摘要', akshare: 'AKShare',
  baostock: 'BaoStock',
};

export function sourceLabel(source: string) {
  return Object.hasOwn(sources, source) ? sources[source] : source;
}

export function percentagePoints(value: string | null, signed = false) {
  return formatPercent(value?.trim() ? Number(value) / 100 : null, { signed });
}

export function Change({ value }: { value: string | null }) {
  const number = Number(value);
  return <DecimalValue raw={value} formatted={percentagePoints(value, true)}
    className={number > 0 ? 'market-up' : number < 0 ? 'market-down' : undefined} />;
}

function citationUrl(value: string) {
  try {
    const url = new URL(value);
    if (url.protocol === 'http:' || url.protocol === 'https:') return url.href;
  } catch {
    return undefined;
  }
}

export function Citations({ items }: { items: Citation[] }) {
  if (!items.length) return <p className="cp-meta">暂无可核对的出处。</p>;
  return <ul className="cp-sources" aria-label="出处">{items.map((item, index) => {
    const url = citationUrl(item.source_url);
    return <li key={index}>
      {url ? <a href={url} target="_blank" rel="noreferrer">{item.title} <span aria-hidden="true">↗</span></a> : item.title}
      <span className="cp-meta">{item.source_name} · <MarketTime value={item.published_at} /></span>
    </li>;
  })}</ul>;
}

type Load<T> = (signal: AbortSignal) => Promise<T>;
type Result<T> = { data: T; error?: never } | { error: string; data?: never };

export function useCopilotLoad<T>(load: Load<T> | null, delay = 0) {
  const [result, setResult] = useState<{ load: Load<T>; value: Result<T> }>();
  useEffect(() => {
    if (!load) return;
    const controller = new AbortController();
    const start = () => {
      load(controller.signal).then(
        (data) => { if (!controller.signal.aborted) setResult({ load, value: { data } }); },
        (error: unknown) => {
          if (!controller.signal.aborted) setResult({ load, value: { error: errorMessage(error) } });
        },
      );
    };
    const timer = delay ? setTimeout(start, delay) : undefined;
    if (!delay) start();
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [load, delay]);
  return result?.load === load ? result?.value : undefined;
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : '稍后再试。';
}
