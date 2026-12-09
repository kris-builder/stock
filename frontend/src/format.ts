type DisplayNumber = string | number | null | undefined;

function numeric(raw: DisplayNumber): number | undefined {
  if (raw == null || (typeof raw === 'string' && !raw.trim())) return;
  const value = Number(raw);
  return Number.isFinite(value) ? value : undefined;
}

function grouped(value: number, decimals: number): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

export function formatPercent(raw: DisplayNumber, { signed = true, decimals = 2 } = {}): string {
  const value = numeric(raw);
  if (value === undefined) return '—';
  const percent = value * 100;
  if (Math.abs(percent) < 0.5 * 10 ** -decimals) return `${(0).toFixed(decimals)}%`;
  return `${signed && percent > 0 ? '+' : ''}${percent.toFixed(decimals)}%`;
}

export function formatDrawdown(raw: DisplayNumber): string {
  const value = numeric(raw);
  if (value === undefined) return '—';
  if (value === 0) return '0.00%';
  return '-' + formatPercent(Math.abs(value), { signed: false });
}

export function formatCurrency(raw: DisplayNumber, { signed = false } = {}): string {
  const value = numeric(raw);
  if (value === undefined) return '—';
  const sign = value < 0 ? '-' : signed && value > 0 ? '+' : '';
  return `${sign}¥${grouped(Math.abs(value), 2)}`;
}

export function formatSignedCurrency(raw: DisplayNumber): string {
  return formatCurrency(raw, { signed: true });
}

export function formatPrice(raw: DisplayNumber): string {
  return numeric(raw)?.toFixed(3) ?? '—';
}

export function formatRatio(raw: DisplayNumber, suffix = ''): string {
  const value = numeric(raw);
  return value === undefined ? '—' : value.toFixed(2) + suffix;
}

export function formatInteger(raw: DisplayNumber, suffix = ''): string {
  const value = numeric(raw);
  return value === undefined ? '—' : grouped(value, 0) + suffix;
}

export function formatVolume(raw: number | null | undefined): string {
  if (raw == null || !Number.isFinite(raw)) return '—';
  if (raw >= 1e8) return (raw / 1e8).toFixed(2) + '亿';
  if (raw >= 1e4) return grouped(raw / 1e4, 1) + '万';
  return formatInteger(raw);
}

export function formatUsd(raw: DisplayNumber): string {
  const value = numeric(raw);
  return value === undefined ? '—' : `${value < 0 ? '-' : ''}$${Math.abs(value).toFixed(4)}`;
}
