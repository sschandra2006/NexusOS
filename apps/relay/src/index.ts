/**
 * NEXUS Store-and-Forward Mobile Command Relay (Cloudflare Worker + D1).
 *
 * Security model:
 * - Separate high-entropy secrets (set via `wrangler secret put`):
 *     MOBILE_TOKEN  -> can ONLY enqueue, list, and cancel queued commands
 *     DESKTOP_TOKEN -> can claim pending commands, post results, and send heartbeats
 * - Zero AI models and zero vault credentials stored in the cloud.
 * - Constant-time token comparison via Web Crypto SHA-256 + timingSafeEqual fallback.
 * - Atomic `queued -> claimed` transitions prevent double execution on Desktop.
 * - Hourly cron prunes completed/expired rows older than 14 days and expired R2 objects.
 */

export interface Env {
  DB: D1Database;
  MOBILE_TOKEN: string;
  DESKTOP_TOKEN: string;
  /** Optional Cloudflare R2 bucket for 1-hour encrypted/temp laptop -> phone file handoff. */
  FILES?: R2Bucket;
}

const MAX_COMMAND_CHARS = 2000;
const MAX_RESULT_CHARS = 3000;
const DEFAULT_TTL_HOURS = 12;
const MAX_FILE_BYTES = 25 * 1024 * 1024;
const BLOCKED_FILE_EXTS = new Set([
  '.exe', '.bat', '.cmd', '.ps1', '.vbs', '.js', '.jse', '.msi', '.scr',
  '.com', '.pif', '.dll', '.sys', '.key', '.pem', '.pfx', '.p12', '.kdbx',
  '.env', '.sqlite', '.db',
]);

function safeFilename(raw: string | null): string {
  const base = String(raw || 'file.bin').replace(/[/\\]/g, '_').replace(/[\r\n\0"<>:|?*]/g, '_').trim();
  return (base || 'file.bin').slice(0, 120);
}

function fileExt(name: string): string {
  const dot = name.lastIndexOf('.');
  return dot >= 0 ? name.slice(dot).toLowerCase() : '';
}

const CORS_HEADERS: Record<string, string> = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, DELETE, OPTIONS',
  'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-File-Name, X-TTL-Sec, X-File-Enc, X-File-Nonce',
  'Access-Control-Expose-Headers': 'X-File-Name, X-File-Enc, X-File-Nonce',
  'Access-Control-Max-Age': '86400',
};

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      ...CORS_HEADERS,
    },
  });
}

async function sha256Hex(input: string): Promise<string> {
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(input));
  return Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

async function bearerEquals(authHeader: string | null, expectedSecret: string | undefined): Promise<boolean> {
  if (!authHeader || !expectedSecret) return false;
  const match = authHeader.match(/^Bearer\s+(.+)$/i);
  if (!match) return false;
  const provided = match[1].trim();
  if (!provided) return false;
  const [a, b] = await Promise.all([sha256Hex(provided), sha256Hex(expectedSecret)]);
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.min(a.length, b.length); i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

const MOBILE_HTML = `<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="theme-color" content="#070709" />
  <title>NEXUS Mobile Relay</title>
  <style>
    :root { color-scheme: dark; --bg:#070709; --card:#0f0f13; --bd:rgba(255,255,255,0.09); --red:#dc2626; --muted:#a1a1aa; }
    * { box-sizing: border-box; }
    body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:#f4f4f5; }
    header { position:sticky; top:0; background:rgba(10,10,13,.92); backdrop-filter:blur(10px); border-bottom:1px solid var(--bd); padding:14px 16px; display:flex; align-items:center; justify-content:space-between; }
    .dot { width:8px; height:8px; border-radius:99px; background:#52525b; display:inline-block; margin-right:8px; }
    .dot.on { background:var(--red); box-shadow:0 0 10px var(--red); }
    main { max-width:520px; margin:0 auto; padding:16px; display:flex; flex-direction:column; gap:14px; }
    .card { background:var(--card); border:1px solid var(--bd); border-radius:16px; padding:14px; }
    textarea, select, input { width:100%; background:#09090c; color:#f4f4f5; border:1px solid var(--bd); border-radius:12px; padding:10px 12px; font-size:15px; }
    .row { display:flex; gap:8px; align-items:center; margin-top:10px; }
    button { border:1px solid var(--bd); background:#18181d; color:#f4f4f5; border-radius:12px; padding:10px 14px; font-size:13px; font-weight:600; cursor:pointer; }
    button.primary { background:var(--red); border-color:var(--red); flex:1; }
    .small { font-size:12px; color:var(--muted); }
    .item { border-top:1px solid var(--bd); padding:10px 0; }
    .item:first-child { border-top:none; padding-top:0; }
    .badge { font-family:ui-monospace,monospace; font-size:10px; padding:2px 6px; border-radius:6px; background:#18181d; border:1px solid var(--bd); color:#d4d4d8; }
  </style>
</head>
<body>
  <header>
    <div><span id="dot" class="dot"></span><strong>NEXUS Mobile Relay</strong></div>
    <button id="keyBtn" style="padding:5px 10px;font-size:11px;">Pair Key</button>
  </header>
  <main>
    <div class="card">
      <div id="hbText" class="small">Checking desktop status...</div>
    </div>
    <div class="card">
      <form id="f">
        <textarea id="cmd" rows="2" placeholder="Send a command (stored safely even if your PC is off)..."></textarea>
        <div class="row">
          <select id="ttl" style="width:110px;font-size:12px;">
            <option value="1">TTL: 1h</option>
            <option value="12" selected>TTL: 12h</option>
            <option value="72">TTL: 3d</option>
          </select>
          <button type="button" id="micBtn">Mic</button>
          <button type="submit" class="primary">Queue Command</button>
        </div>
      </form>
      <div id="msg" class="small" style="margin-top:8px;"></div>
    </div>
    <div class="card">
      <div class="small" style="font-weight:600;margin-bottom:8px;">Command Mailbox</div>
      <div id="list" class="small">No commands yet.</div>
    </div>
  </main>
  <script>
    const KEY = 'nexus_relay_mobile_token';
    const tok = () => localStorage.getItem(KEY) || '';
    const esc = (s) => String(s||'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    async function api(path, opts={}) {
      const r = await fetch(path, { ...opts, headers: { 'Content-Type':'application/json', 'Authorization':'Bearer '+tok(), ...(opts.headers||{}) } });
      const d = await r.json().catch(()=>({}));
      if (!r.ok) throw new Error(d.error || ('HTTP '+r.status));
      return d;
    }
    async function refresh() {
      if (!tok()) { document.getElementById('hbText').textContent = 'Tap Pair Key to enter your MOBILE_TOKEN.'; return; }
      try {
        const d = await api('/api/relay/commands');
        const hb = d.desktop;
        const recent = hb && hb.last_seen_at && (Date.now() - Date.parse(hb.last_seen_at)) < 90000;
        document.getElementById('dot').className = recent ? 'dot on' : 'dot';
        document.getElementById('hbText').textContent = recent
          ? 'Desktop ONLINE (' + (hb.active_model || 'idle') + ' · ' + (hb.vram_mb || 0) + ' MB VRAM)'
          : 'Desktop OFFLINE — commands are stored and run on next Desktop Start Check.';
        const list = document.getElementById('list');
        if (!d.commands.length) { list.textContent = 'No commands yet.'; return; }
        list.innerHTML = d.commands.map(c =>
          '<div class="item">' +
            '<div style="display:flex;justify-content:space-between;gap:8px;"><strong>'+esc(c.payload_enc ? '[Encrypted command]' : c.command_text)+'</strong><span class="badge">'+esc(c.status)+'</span></div>' +
            (c.result_summary ? '<div class="small" style="margin-top:4px;color:#e4e4e7;">'+esc(c.result_enc ? '[Encrypted reply — open in NexusMobile APK]' : c.result_summary)+'</div>' : '') +
            (c.attachment_file_id && !c.attachment_enc ? '<div class="small" style="margin-top:6px;"><button type="button" data-dl-id="'+esc(c.attachment_file_id)+'" data-dl-name="'+esc(c.attachment_filename||'file.pdf')+'" style="padding:5px 10px;font-size:11px;">Download '+esc(c.attachment_filename||'file')+'</button></div>' : '') +
            '<div class="small" style="margin-top:4px;">'+esc(String(c.created_at||'').slice(0,19).replace('T',' ')) +
            (c.status==='queued' ? ' · <a href="#" style="color:#fca5a5;" data-cancel-id="'+esc(c.id)+'">Cancel</a>' : '') + '</div>' +
          '</div>'
        ).join('');
        list.querySelectorAll('[data-cancel-id]').forEach(el => {
          el.addEventListener('click', (ev) => { ev.preventDefault(); cancelCmd(el.getAttribute('data-cancel-id') || ''); });
        });
        list.querySelectorAll('[data-dl-id]').forEach(el => {
          el.addEventListener('click', async () => {
            const id = el.getAttribute('data-dl-id') || '';
            const name = el.getAttribute('data-dl-name') || 'file.pdf';
            try {
              const r = await fetch('/api/relay/files/' + encodeURIComponent(id), { headers: { 'Authorization': 'Bearer ' + tok() } });
              if (!r.ok) throw new Error('HTTP ' + r.status);
              const blob = await r.blob();
              const a = document.createElement('a');
              a.href = URL.createObjectURL(blob);
              a.download = name;
              a.click();
              setTimeout(() => URL.revokeObjectURL(a.href), 5000);
            } catch (e) { alert('Download failed: ' + e.message); }
          });
        });
      } catch (e) {
        document.getElementById('hbText').textContent = 'Relay error: ' + e.message;
      }
    }
    window.cancelCmd = async (id) => { try { await api('/api/relay/commands/' + encodeURIComponent(id), { method:'DELETE' }); refresh(); } catch (e) { alert(e.message); } };
    document.getElementById('keyBtn').onclick = () => {
      const next = prompt('Enter MOBILE_TOKEN for NEXUS Relay:', tok());
      if (next !== null) { if (next.trim()) localStorage.setItem(KEY, next.trim()); else localStorage.removeItem(KEY); refresh(); }
    };
    document.getElementById('f').onsubmit = async (e) => {
      e.preventDefault();
      const text = document.getElementById('cmd').value.trim();
      const ttl = Number(document.getElementById('ttl').value || 12);
      if (!text) return;
      try {
        await api('/api/relay/commands', { method:'POST', body: JSON.stringify({ id: crypto.randomUUID(), command_text: text, ttl_hours: ttl }) });
        document.getElementById('cmd').value = '';
        document.getElementById('msg').textContent = 'Stored in mailbox — Desktop will execute automatically when online.';
        refresh();
      } catch (err) { document.getElementById('msg').textContent = 'Error: ' + err.message; }
    };
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    document.getElementById('micBtn').onclick = () => {
      if (!SR) { alert('Voice input requires Chrome or Safari on HTTPS.'); return; }
      const r = new SR(); r.lang = 'en-US';
      const btn = document.getElementById('micBtn'); btn.textContent = '...';
      r.onresult = (ev) => { const t = ev.results?.[0]?.[0]?.transcript || ''; document.getElementById('cmd').value = t; };
      r.onend = () => { btn.textContent = 'Mic'; };
      r.onerror = () => { btn.textContent = 'Mic'; };
      r.start();
    };
    refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  </script>
</body>
</html>`;

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method;

    if (method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    // Serve thin HTTPS Mobile PWA (zero secrets in HTML)
    if (method === 'GET' && (path === '/' || path === '/mobile' || path === '/mobile/')) {
      return new Response(MOBILE_HTML, {
        headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' },
      });
    }

    if (method === 'GET' && path === '/api/health') {
      return json({ ok: true, service: 'nexus-relay' });
    }

    const auth = request.headers.get('Authorization');

    // --- Mobile endpoints (MOBILE_TOKEN only) ---
    if (path === '/api/relay/commands' && method === 'POST') {
      if (!(await bearerEquals(auth, env.MOBILE_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      const text = String(body.command_text ?? '').trim();
      if (!text || text.length > MAX_COMMAND_CHARS) {
        return json({ error: `command_text must be 1..${MAX_COMMAND_CHARS} chars` }, 400);
      }
      const id = String(body.id || crypto.randomUUID()).slice(0, 80);
      const deviceId = String(body.device_id || 'mobile').slice(0, 80);
      const ttlHours = Math.max(1, Math.min(168, Number(body.ttl_hours ?? DEFAULT_TTL_HOURS) || DEFAULT_TTL_HOURS));
      const now = new Date();
      const nowIso = now.toISOString();
      const expiresIso = new Date(now.getTime() + ttlHours * 3600 * 1000).toISOString();
      const enc = body.payload_enc ? 1 : 0;
      const nonce = body.nonce ? String(body.nonce).slice(0, 128) : null;

      const ins = await env.DB.prepare(
        `INSERT INTO command_queue
          (id, device_id, command_text, payload_enc, nonce, status, expires_at, created_at, updated_at)
         VALUES (?1, ?2, ?3, ?4, ?5, 'queued', ?6, ?7, ?7)
         ON CONFLICT(id) DO NOTHING`
      )
        .bind(id, deviceId, text, enc, nonce, expiresIso, nowIso)
        .run();

      const inserted = (ins.meta?.changes ?? 0) > 0;
      console.log(JSON.stringify({ event: inserted ? 'command_queued' : 'command_duplicate', id, deviceId, ttlHours }));
      return json({ id, status: 'queued', duplicate: !inserted, expires_at: expiresIso, created_at: nowIso }, inserted ? 201 : 200);
    }

    if (path === '/api/relay/commands' && method === 'GET') {
      if (!(await bearerEquals(auth, env.MOBILE_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      const rows = await env.DB.prepare(
        `SELECT id, device_id, command_text, payload_enc, nonce, status,
                result_summary, result_enc, result_nonce,
                attachment_file_id, attachment_filename, attachment_size_bytes, attachment_enc, attachment_nonce,
                provider, decision_route, created_at, expires_at, finished_at
         FROM command_queue ORDER BY created_at DESC LIMIT 30`
      ).all();
      const hb = await env.DB.prepare(
        `SELECT desktop_id, status, active_model, vram_mb, last_seen_at FROM desktop_heartbeat WHERE desktop_id = 'primary'`
      ).first();
      return json({ commands: rows.results ?? [], desktop: hb ?? null });
    }

    const delMatch = path.match(/^\/api\/relay\/commands\/([^/]+)$/);
    if (delMatch && method === 'DELETE') {
      if (!(await bearerEquals(auth, env.MOBILE_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      let id: string;
      try { id = decodeURIComponent(delMatch[1]); } catch { return json({ error: 'Invalid command id' }, 400); }
      const res = await env.DB.prepare(
        `DELETE FROM command_queue WHERE id = ?1 AND status = 'queued'`
      )
        .bind(id)
        .run();
      return json({ deleted: (res.meta?.changes ?? 0) > 0, id });
    }

    // --- Desktop endpoints (DESKTOP_TOKEN only) ---
    if (path === '/api/relay/heartbeat' && method === 'POST') {
      if (!(await bearerEquals(auth, env.DESKTOP_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      const nowIso = new Date().toISOString();
      const rawVram = Number(body.vram_mb ?? 0);
      const safeVram = Number.isFinite(rawVram) ? Math.max(0, Math.round(rawVram)) : 0;
      await env.DB.prepare(
        `INSERT INTO desktop_heartbeat (desktop_id, status, active_model, vram_mb, last_seen_at)
         VALUES ('primary', ?1, ?2, ?3, ?4)
         ON CONFLICT(desktop_id) DO UPDATE SET
           status = excluded.status,
           active_model = excluded.active_model,
           vram_mb = excluded.vram_mb,
           last_seen_at = excluded.last_seen_at`
      )
        .bind(
          String(body.status || 'online').slice(0, 32),
          String(body.active_model || 'idle').slice(0, 80),
          safeVram,
          nowIso
        )
        .run();
      return json({ ok: true, last_seen_at: nowIso });
    }

    if (path === '/api/relay/pending' && method === 'GET') {
      if (!(await bearerEquals(auth, env.DESKTOP_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      const rawLimit = Number(url.searchParams.get('limit') || 10);
      const limit = Math.max(1, Math.min(25, Number.isFinite(rawLimit) ? Math.trunc(rawLimit) : 10));
      const nowIso = new Date().toISOString();

      // Mark overdue commands expired and reclaim stale claims (>5 min lease)
      const reclaimCutoff = new Date(Date.now() - 5 * 60 * 1000).toISOString();
      await env.DB.batch([
        env.DB.prepare(
          `UPDATE command_queue SET status = 'expired', updated_at = ?1
           WHERE status IN ('queued', 'claimed') AND expires_at < ?1`
        ).bind(nowIso),
        env.DB.prepare(
          `UPDATE command_queue SET status = 'queued', claimed_by = NULL, claimed_at = NULL, updated_at = ?1
           WHERE status = 'claimed' AND claimed_at < ?2 AND expires_at >= ?1`
        ).bind(nowIso, reclaimCutoff),
      ]);

      const claimedRes = await env.DB.prepare(
        `UPDATE command_queue
         SET status = 'claimed', claimed_by = 'primary', claimed_at = ?1, updated_at = ?1
         WHERE id IN (
           SELECT id FROM command_queue
           WHERE status = 'queued'
           ORDER BY priority DESC, created_at ASC
           LIMIT ?2
         ) AND status = 'queued'
         RETURNING id, device_id, command_text, payload_enc, nonce, status, expires_at, created_at, claimed_at`
      )
        .bind(nowIso, limit)
        .all();

      const claimed = (claimedRes.results ?? []) as Array<Record<string, unknown>>;
      console.log(JSON.stringify({ event: 'commands_claimed', count: claimed.length }));
      return json({ commands: claimed });
    }

    const progMatch = path.match(/^\/api\/relay\/commands\/([^/]+)\/progress$/);
    if (progMatch && method === 'POST') {
      if (!(await bearerEquals(auth, env.DESKTOP_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      let id: string;
      try { id = decodeURIComponent(progMatch[1]); } catch { return json({ error: 'Invalid command id' }, 400); }
      const nowIso = new Date().toISOString();
      const upd = await env.DB.prepare(
        `UPDATE command_queue SET claimed_at = ?1, updated_at = ?1 WHERE id = ?2 AND status = 'claimed'`
      )
        .bind(nowIso, id)
        .run();
      return json({ ok: (upd.meta?.changes ?? 0) > 0, id, claimed_at: nowIso });
    }

    const resMatch = path.match(/^\/api\/relay\/commands\/([^/]+)\/result$/);
    if (resMatch && method === 'POST') {
      if (!(await bearerEquals(auth, env.DESKTOP_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      let id: string;
      try { id = decodeURIComponent(resMatch[1]); } catch { return json({ error: 'Invalid command id' }, 400); }
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      const nowIso = new Date().toISOString();
      const allowed = new Set(['completed', 'blocked', 'failed', 'expired', 'needs_desktop']);
      const rawStatus = String(body.status || 'completed');
      const status = allowed.has(rawStatus) ? rawStatus : 'failed';
      const resultEnc = body.result_enc ? 1 : 0;
      const resultNonce = body.result_nonce ? String(body.result_nonce).slice(0, 128) : null;
      const attId = body.attachment_file_id ? String(body.attachment_file_id).slice(0, 80) : null;
      const attName = attId && body.attachment_filename ? safeFilename(String(body.attachment_filename)) : null;
      const attSize = attId && Number.isFinite(Number(body.attachment_size_bytes)) ? Math.max(0, Math.round(Number(body.attachment_size_bytes))) : null;
      const attEnc = attId && body.attachment_enc ? 1 : 0;
      const attNonce = attId && body.attachment_nonce ? String(body.attachment_nonce).slice(0, 128) : null;

      if (attId) {
        const exists = await env.DB.prepare(`SELECT id FROM file_transfers WHERE id = ?1`).bind(attId).first();
        if (!exists) return json({ error: 'Referenced attachment_file_id not found' }, 400);
      }

      const upd = await env.DB.prepare(
        `UPDATE command_queue
         SET status = ?1, result_summary = ?2, result_enc = ?3, result_nonce = ?4,
             attachment_file_id = ?5, attachment_filename = ?6, attachment_size_bytes = ?7,
             attachment_enc = ?8, attachment_nonce = ?9,
             provider = ?10, decision_route = ?11, finished_at = ?12, updated_at = ?12
         WHERE id = ?13 AND status = 'claimed'`
      )
        .bind(
          status,
          String(body.result_summary || '').slice(0, resultEnc ? 6000 : MAX_RESULT_CHARS),
          resultEnc,
          resultNonce,
          attId,
          attName,
          attSize,
          attEnc,
          attNonce,
          String(body.provider || '').slice(0, 64),
          String(body.decision_route || '').slice(0, 64),
          nowIso,
          id
        )
        .run();
      const updated = (upd.meta?.changes ?? 0) > 0;
      return json({ ok: updated, updated, id, status }, updated ? 200 : 409);
    }

    // --- Optional R2 temp file handoff (Desktop uploads, Mobile downloads, 1-hr default TTL) ---
    if (path === '/api/relay/files' && method === 'GET') {
      if (!(await bearerEquals(auth, env.MOBILE_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      if (!env.FILES) return json({ files: [], r2_configured: false });
      const nowIso = new Date().toISOString();
      const rows = await env.DB.prepare(
        `SELECT id, filename, content_type, size_bytes, enc, nonce, expires_at, created_at
         FROM file_transfers WHERE expires_at >= ?1 ORDER BY created_at DESC LIMIT 20`
      )
        .bind(nowIso)
        .all();
      return json({ files: rows.results ?? [], r2_configured: true });
    }

    if (path === '/api/relay/files' && method === 'POST') {
      if (!(await bearerEquals(auth, env.DESKTOP_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      if (!env.FILES) return json({ error: 'r2_not_configured' }, 501);
      const declaredLen = Number(request.headers.get('Content-Length') || '0');
      if (declaredLen > MAX_FILE_BYTES + 1024) {
        return json({ error: 'File exceeds 25 MB limit' }, 413);
      }
      const fname = safeFilename(request.headers.get('X-File-Name'));
      if (BLOCKED_FILE_EXTS.has(fileExt(fname)) || fname.toLowerCase().startsWith('.env')) {
        return json({ error: 'Blocked file type for relay transfer' }, 400);
      }
      const bytes = await request.arrayBuffer();
      if (bytes.byteLength === 0 || bytes.byteLength > MAX_FILE_BYTES + 1024) {
        return json({ error: 'Invalid file size (must be 1..26215424 bytes)' }, 400);
      }
      const ttlSec = Math.max(300, Math.min(86400, Number(request.headers.get('X-TTL-Sec') || 3600) || 3600));
      const fileEnc = request.headers.get('X-File-Enc') === '1' ? 1 : 0;
      const fileNonce = fileEnc ? String(request.headers.get('X-File-Nonce') || '').slice(0, 128) : null;
      const now = new Date();
      const expiresIso = new Date(now.getTime() + ttlSec * 1000).toISOString();
      const fileId = crypto.randomUUID();
      const mime = String(request.headers.get('Content-Type') || 'application/octet-stream').slice(0, 120);
      await env.FILES.put(fileId, bytes, {
        httpMetadata: { contentType: fileEnc ? 'application/octet-stream' : mime },
        customMetadata: { filename: fname, expires_at: expiresIso, enc: String(fileEnc) },
      });
      await env.DB.prepare(
        `INSERT INTO file_transfers (id, filename, content_type, size_bytes, enc, nonce, expires_at, created_at)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)`
      )
        .bind(fileId, fname, mime, bytes.byteLength, fileEnc, fileNonce, expiresIso, now.toISOString())
        .run();
      console.log(JSON.stringify({ event: 'file_uploaded', fileId, sizeBytes: bytes.byteLength, ttlSec, fileEnc }));
      return json({
        file_id: fileId,
        filename: fname,
        size_bytes: bytes.byteLength,
        enc: Boolean(fileEnc),
        nonce: fileNonce || '',
        expires_at: expiresIso,
        download_path: `/api/relay/files/${fileId}`,
      }, 201);
    }

    const fileMatch = path.match(/^\/api\/relay\/files\/([^/]+)$/);
    if (fileMatch && method === 'GET') {
      if (!(await bearerEquals(auth, env.MOBILE_TOKEN))) return json({ error: 'Unauthorized' }, 401);
      if (!env.FILES) return json({ error: 'r2_not_configured' }, 501);
      let fileId: string;
      try { fileId = decodeURIComponent(fileMatch[1]); } catch { return json({ error: 'Invalid file id' }, 400); }
      const meta = await env.DB.prepare(
        `SELECT id, filename, content_type, enc, nonce, expires_at FROM file_transfers WHERE id = ?1`
      )
        .bind(fileId)
        .first<{ id: string; filename: string; content_type: string; enc: number; nonce: string | null; expires_at: string }>();
      if (!meta || meta.expires_at < new Date().toISOString()) {
        return json({ error: 'File expired or not found' }, 404);
      }
      const obj = await env.FILES.get(fileId);
      if (!obj) return json({ error: 'File object missing' }, 404);
      const headers: Record<string, string> = {
        'Content-Type': meta.enc ? 'application/octet-stream' : (meta.content_type || 'application/octet-stream'),
        'Content-Disposition': `attachment; filename="${safeFilename(meta.filename)}"`,
        'Cache-Control': 'no-store',
        'X-File-Name': safeFilename(meta.filename),
        'X-File-Enc': meta.enc ? '1' : '0',
        ...CORS_HEADERS,
      };
      if (meta.enc && meta.nonce) headers['X-File-Nonce'] = meta.nonce;
      return new Response(obj.body, { headers });
    }

    return json({ error: 'Not found' }, 404);
  },

  async scheduled(_controller: ScheduledController, env: Env): Promise<void> {
    const nowIso = new Date().toISOString();
    const cutoff = new Date(Date.now() - 14 * 24 * 3600 * 1000).toISOString();
    await env.DB.prepare(
      `DELETE FROM command_queue WHERE status IN ('completed', 'blocked', 'failed', 'expired') AND updated_at < ?1`
    )
      .bind(cutoff)
      .run();
    if (env.FILES) {
      const expired = await env.DB.prepare(
        `SELECT id FROM file_transfers WHERE expires_at < ?1 LIMIT 200`
      )
        .bind(nowIso)
        .all<{ id: string }>();
      for (const row of expired.results ?? []) {
        await env.FILES.delete(row.id);
      }
      await env.DB.prepare(`DELETE FROM file_transfers WHERE expires_at < ?1`).bind(nowIso).run();
    }
  },
};
