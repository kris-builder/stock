export type Transport = (path: string, init?: RequestInit) => Promise<Response>;

interface ErrorBody {
  code: string;
  message: string;
  details: unknown[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly requestId: string | null,
    readonly body: ErrorBody,
    readonly details: Record<string, unknown> = {},
  ) {
    super(body.message);
  }
}

export async function readEvents(
  body: ReadableStream<Uint8Array>, consume: (name: string, payload: string) => boolean, label: string,
) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let skipLeadingLf = false;
  let eventName = '';
  let dataLines: string[] = [];

  function readLine(line: string) {
    if (!line) {
      const name = eventName;
      const payload = dataLines.join('\n');
      eventName = '';
      dataLines = [];
      return consume(name, payload);
    }
    const separator = line.indexOf(':');
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '');
    if (field === 'event') eventName = value;
    if (field === 'data') dataLines.push(value);
    return false;
  }

  try {
    for (;;) {
      const { value, done } = await reader.read();
      const chunk = decoder.decode(value, { stream: !done });
      if (!chunk && !done) continue;
      pending += skipLeadingLf && chunk.startsWith('\n') ? chunk.slice(1) : chunk;
      skipLeadingLf = chunk.endsWith('\r');
      const lines = pending.split(/\r\n|\n|\r/);
      pending = lines.pop() ?? '';
      if (lines.some(readLine)) return;
      if (done) throw new Error(label + '事件流在运行结束前断开');
    }
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function createIdempotencyKeys() {
  const keys = new Map<string, string>();
  const identity = (scope: string, body: object) => JSON.stringify([scope, body]);
  return {
    for(scope: string, body: object) {
      const request = identity(scope, body);
      const key = keys.get(request) ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
        byte.toString(16).padStart(2, '0')).join('');
      keys.set(request, key);
      return key;
    },
    complete(scope: string, body: object) {
      keys.delete(identity(scope, body));
    },
  };
}
