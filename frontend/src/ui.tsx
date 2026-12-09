import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError } from './api';

export function useTask() {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [requestId, setRequestId] = useState<string | null>(null);

  async function run(task: (track: (id: string | null) => void) => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError(null);
    setRequestId(null);
    try {
      await task(setRequestId);
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) setError(error);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return { busy, error, requestId, run };
}

export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError) return (
    <div className="notice error" role="alert">
      <strong>{error.body.code}</strong> · {error.body.message}
      {error.body.details.length > 0 && <ul>{error.body.details.map((detail, index) =>
        <li key={index}>{typeof detail === 'string' ? detail : JSON.stringify(detail)}</li>)}</ul>}
      <RequestId id={error.requestId} />
    </div>
  );
  return <div className="notice error" role="alert">{error instanceof Error ? error.message : String(error)}</div>;
}

export function RequestId({ id }: { id: string | null }) {
  return id ? <small className="request-id">X-Request-Id <code>{id}</code></small> : null;
}

export function Panel({ title, children, beside, className }: { title: string; children: ReactNode; beside?: ReactNode; className?: string }) {
  return <section className={className ? 'panel ' + className : 'panel'}><header className="panel-heading"><h2>{title}</h2>{beside}</header>{children}</section>;
}

export function DecimalValue({ raw, formatted, className }: {
  raw: string | number | null | undefined; formatted: string; className?: string;
}) {
  return <span title={raw != null ? String(raw) : undefined} className={className ? 'tabular-nums ' + className : 'tabular-nums'}>{formatted}</span>;
}

export function Metric({ label, value }: { label: string; value: ReactNode }) {
  return <div className="metric"><span>{label}</span><strong>{value}</strong></div>;
}

export function Table({ headers, rows, empty = '暂无记录。' }: {
  headers: string[]; rows: Array<{ id: string | number; cells: ReactNode[] }>; empty?: string;
}) {
  if (!rows.length) return <p className="empty">{empty}</p>;
  return <div className="table-wrap"><table>
    <thead><tr>{headers.map((name, index) => <th key={name + '-' + index} scope="col">{name}</th>)}</tr></thead>
    <tbody>{rows.map(({ id, cells }) => <tr key={id}>{cells.map((cell, index) => <td key={headers[index] + '-' + index}>{cell}</td>)}</tr>)}</tbody>
  </table></div>;
}
