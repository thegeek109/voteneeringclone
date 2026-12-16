/**
 * How the outbox talks to the network. A Transport either returns the
 * server's answer (any status) or throws NetworkError when no answer came
 * back (offline, dropped connection, timeout). Tests pass a fake server.
 */
import { errorMessage } from "../api/client.ts";

export interface HttpRequest {
  method: string;
  /** "/api/v1/..." for our API, or the upload link the server gave. */
  url: string;
  headers?: Record<string, string>;
  json?: unknown;
  body?: ArrayBuffer;
}

export interface HttpResponse {
  status: number;
  body: unknown;
}

export type Transport = (req: HttpRequest) => Promise<HttpResponse>;

export class NetworkError extends Error {
  constructor(message = "No connection.") {
    super(message);
    this.name = "NetworkError";
  }
}

export class HttpError extends Error {
  readonly status: number;

  constructor(status: number, body: unknown) {
    super(errorMessage(body, status));
    this.name = "HttpError";
    this.status = status;
  }
}

/** No answer within this long counts as no connection (the item is retried). */
export const REQUEST_TIMEOUT_MS = 60_000;
/** Uploads of a large original on a slow line get longer. */
export const UPLOAD_TIMEOUT_MS = 5 * 60_000;

export function fetchTransport(fetchFn: typeof fetch = globalThis.fetch.bind(globalThis)): Transport {
  return async (req) => {
    const controller = new AbortController();
    const timeout = setTimeout(
      () => controller.abort(),
      req.body ? UPLOAD_TIMEOUT_MS : REQUEST_TIMEOUT_MS,
    );
    let response: Response;
    try {
      response = await fetchFn(req.url, {
        method: req.method,
        // Our own cookies go only to our own address, never to the photo store.
        credentials: "same-origin",
        headers: {
          ...(req.json !== undefined ? { "Content-Type": "application/json", Accept: "application/json" } : {}),
          ...req.headers,
        },
        body: req.json !== undefined ? JSON.stringify(req.json) : req.body,
        signal: controller.signal,
      });
    } catch {
      throw new NetworkError();
    } finally {
      clearTimeout(timeout);
    }
    const text = await response.text().catch(() => "");
    let body: unknown = null;
    if (text) {
      try {
        body = JSON.parse(text);
      } catch {
        body = text;
      }
    }
    return { status: response.status, body };
  };
}
