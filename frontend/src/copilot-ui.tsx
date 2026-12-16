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
  redis_cache: '行情走势',
  postgresql_cache: '历史行情',
  postgres_cache: '历史行情',
  catalog_cache: '证券目录',
  akshare_financial_abstract: '公开财务报表',
  akshare: '公开行情数据',
  baostock: '公开行情数据',
  postgresql_rag: '公开公告与资讯',
  eod_brief: '盘后异动简报',
  etf_profile: 'ETF 持仓与行业分布',
  cailianpress_wire: '财联社实时电报',
  eastmoney_wire: '东方财富快讯',
};

export function sourceLabel(source: string) {
  if (Object.hasOwn(sources, source)) return sources[source];
  // Never leak raw backend table/tool/cache identifiers to end users.
  return /^[a-z0-9_-]+$/i.test(source) ? '公开资料' : source;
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
