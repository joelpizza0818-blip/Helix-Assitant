import fs from 'fs';
import os from 'os';
import path from 'path';
import http from 'http';
import { randomBytes, randomUUID, timingSafeEqual } from 'crypto';

export const EPHEMERAL_BROWSER_PORT = 47831;
const EXTENSION_STALE_MS = 12_000;

export function findOrCreateBrowserExtensionToken(): string {
  const candidates: string[] = [];
  const appData = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming');
  for (const dir of [
    'HELIX',
    'desktop',
    path.join('@helix', 'desktop'),
    '@helix-desktop-dev-desktop',
    '@helix-desktop-dev-Helix Assitant',
  ]) {
    candidates.push(path.join(appData, dir, 'browser-extension-token'));
  }
  candidates.push(path.join(os.homedir(), '.helix', 'browser-extension-token'));

  for (const file of candidates) {
    try {
      const value = fs.readFileSync(file, 'utf8').trim();
      if (/^[a-f0-9]{64}$/.test(value)) {
        return value;
      }
    } catch {}
  }

  const fallbackFile = path.join(os.homedir(), '.helix', 'browser-extension-token');
  const token = randomBytes(32).toString('hex');
  try {
    fs.mkdirSync(path.dirname(fallbackFile), { recursive: true });
    fs.writeFileSync(fallbackFile, token, { mode: 0o600 });
  } catch {}
  return token;
}

interface PendingCommand {
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

export class EphemeralBrowserBridge {
  private server: http.Server | null = null;
  private lastPollAt = 0;
  private commandQueue: Array<Record<string, unknown>> = [];
  private pending = new Map<string, PendingCommand>();

  constructor(
    private readonly token: string,
    private readonly onPageSnapshot: (snapshot: Record<string, unknown>) => void,
    private readonly port = EPHEMERAL_BROWSER_PORT,
  ) {}

  public async start(): Promise<boolean> {
    if (this.server?.listening) return true;
    return new Promise((resolve) => {
      const server = http.createServer((req, res) => {
        void this._handleRequest(req, res);
      });
      server.once('error', () => {
        // Port 47831 already bound by HELIX Desktop; reuse Desktop's bridge.
        resolve(false);
      });
      server.listen(this.port, '127.0.0.1', () => {
        this.server = server;
        resolve(true);
      });
    });
  }

  public async close(): Promise<void> {
    for (const p of this.pending.values()) {
      clearTimeout(p.timer);
      p.reject(new Error('Ephemeral browser bridge closed.'));
    }
    this.pending.clear();
    this.commandQueue = [];
    if (!this.server?.listening) return;
    const srv = this.server;
    this.server = null;
    await new Promise<void>((resolve) => {
      srv.close(() => resolve());
    });
  }

  private _isAuthorized(req: http.IncomingMessage): boolean {
    const auth = req.headers.authorization || '';
    if (!auth.startsWith('Bearer ')) return false;
    const provided = auth.slice(7).trim();
    if (provided.length !== this.token.length) return false;
    try {
      return timingSafeEqual(Buffer.from(provided), Buffer.from(this.token));
    } catch {
      return false;
    }
  }

  private _readJson(req: http.IncomingMessage): Promise<Record<string, unknown>> {
    return new Promise((resolve, reject) => {
      let body = '';
      req.on('data', (chunk: Buffer) => {
        body += chunk.toString('utf8');
        if (body.length > 500_000) reject(new Error('Body too large'));
      });
      req.on('end', () => {
        try {
          resolve(body ? (JSON.parse(body) as Record<string, unknown>) : {});
        } catch {
          reject(new Error('Invalid JSON'));
        }
      });
      req.on('error', reject);
    });
  }

  private _sendJson(res: http.ServerResponse, status: number, data: unknown): void {
    res.writeHead(status, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(data));
  }

  private async _handleRequest(req: http.IncomingMessage, res: http.ServerResponse): Promise<void> {
    const origin = req.headers.origin;
    res.setHeader('Access-Control-Allow-Origin', origin || '*');
    res.setHeader('Vary', 'Origin');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Authorization, Content-Type');

    if (req.method === 'OPTIONS') {
      res.writeHead(204);
      res.end();
      return;
    }

    if (!this._isAuthorized(req)) {
      this._sendJson(res, 401, { error: 'Unauthorized' });
      return;
    }

    const reqUrl = new URL(req.url || '/', `http://127.0.0.1:${this.port}`);
    const pathname = reqUrl.pathname;

    if (req.method === 'GET' && pathname === '/status') {
      this._sendJson(res, 200, {
        connected: Date.now() - this.lastPollAt <= EXTENSION_STALE_MS,
        port: this.port,
      });
      return;
    }

    if (req.method === 'GET' && pathname === '/poll') {
      this.lastPollAt = Date.now();
      const command = this.commandQueue.shift() || null;
      this._sendJson(res, 200, { command });
      return;
    }

    if (req.method === 'POST' && pathname === '/page') {
      this.lastPollAt = Date.now();
      try {
        const snapshot = await this._readJson(req);
        this.onPageSnapshot(snapshot);
        this._sendJson(res, 200, { ok: true });
      } catch (err) {
        this._sendJson(res, 400, { error: err instanceof Error ? err.message : 'Bad request' });
      }
      return;
    }

    if (req.method === 'POST' && pathname === '/result') {
      this.lastPollAt = Date.now();
      try {
        const body = await this._readJson(req);
        const id = typeof body.command_id === 'string' ? body.command_id : '';
        const pending = this.pending.get(id);
        if (pending) {
          this.pending.delete(id);
          clearTimeout(pending.timer);
          if (body.ok === false) {
            pending.reject(new Error(String(body.error || 'Command failed')));
          } else {
            pending.resolve(body.result ?? {});
          }
        }
        this._sendJson(res, 200, { ok: true });
      } catch (err) {
        this._sendJson(res, 400, { error: err instanceof Error ? err.message : 'Bad request' });
      }
      return;
    }

    if (req.method === 'POST' && pathname === '/control') {
      if (Date.now() - this.lastPollAt > EXTENSION_STALE_MS) {
        this._sendJson(res, 503, { error: 'Browser companion extension is not connected.' });
        return;
      }
      try {
        const payload = await this._readJson(req);
        const commandId = randomUUID();
        const result = await new Promise((resolve, reject) => {
          const timer = setTimeout(() => {
            this.pending.delete(commandId);
            reject(new Error('Browser companion command timed out.'));
          }, 75_000);
          this.pending.set(commandId, { resolve, reject, timer });
          this.commandQueue.push({ ...payload, command_id: commandId });
        });
        this._sendJson(res, 200, { ok: true, result });
      } catch (err) {
        this._sendJson(res, 502, { error: err instanceof Error ? err.message : 'Control failed' });
      }
      return;
    }

    this._sendJson(res, 404, { error: 'Not found' });
  }
}
