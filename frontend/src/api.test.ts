import { describe, expect, it, vi } from 'vitest';
import { createIdempotencyKeys, readEvents } from './api';
import { createCopilotApi } from './copilot-api';

describe('HTTP contract', () => {
  it('preserves the complete error envelope and request ID', async () => {
    const body = { code: 'INVALID_SYMBOL', message: '无效代码', details: [{ field: 'symbol' }] };
    const api = createCopilotApi(async () => Response.json({ error: body }, {
      status: 422, headers: { 'X-Request-Id': 'req-1' },
    }));
    await expect(api.bars('invalid')).rejects.toMatchObject({ body, status: 422, requestId: 'req-1' });
  });

  it('reuses a key for retries without sharing across request scopes or payloads', () => {
    const keys = createIdempotencyKeys();
    const body = { symbol: '600519.SH' };
    const first = keys.for('add', body);
    expect(keys.for('add', { ...body })).toBe(first);
    expect(keys.for('remove', body)).not.toBe(first);
    expect(keys.for('add', { symbol: '510300.SH' })).not.toBe(first);
    keys.complete('add', body);
    expect(keys.for('add', body)).not.toBe(first);
  });
});

function sse(text: string, close = true) {
  const bytes = new TextEncoder().encode(text);
  const cancel = vi.fn();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < bytes.length; i++) controller.enqueue(bytes.subarray(i, i + 1));
      if (close) controller.close();
    },
    cancel,
  });
  return { body, cancel };
}

describe('SSE contract', () => {
  it('decodes split UTF-8, CRLF and multiline data, then cancels on the terminal event', async () => {
    const { body, cancel } = sse(': keepalive\r\nevent: delta\r\ndata: 你\r\ndata: 好\r\n\r\nevent: done\ndata: {}\n\n', false);
    const consume = vi.fn((name: string, _payload: string) => name === 'done');
    await readEvents(body, consume, '对话');
    expect(consume.mock.calls).toEqual([['delta', '你\n好'], ['done', '{}']]);
    expect(cancel).toHaveBeenCalledOnce();
    expect(body.locked).toBe(false);
  });

  it('handles bare CR separators', async () => {
    const { body } = sse('event: done\rdata: {}\r\r', false);
    const consume = vi.fn(() => true);
    await readEvents(body, consume, '对话');
    expect(consume).toHaveBeenCalledExactlyOnceWith('done', '{}');
  });

  it('rejects an interrupted stream and releases the reader', async () => {
    const { body } = sse('event: delta\ndata: partial\n\n');
    await expect(readEvents(body, () => false, '对话')).rejects.toThrow('对话事件流在运行结束前断开');
    expect(body.locked).toBe(false);
  });
});
