import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import WebTorrent from 'webtorrent';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT_DIR = path.resolve(__dirname, '..');
const CONFIG_PATH = path.join(ROOT_DIR, 'config.json');
const REPORT_PATH = path.join(ROOT_DIR, 'report.html');
const PLAYER_PATH = path.join(__dirname, 'player.html');
const STREAM_TMP_ROOT = path.join(ROOT_DIR, '.cache', 'stream-tmp');

const VIDEO_EXT_RE = /\.(mp4|m4v|mkv|webm|mov|avi|ts|m2ts)$/i;
const HASH_RE = /^[0-9a-f]{40}$/i;
const MAGNET_HASH_RE = /xt=urn:btih:([0-9a-f]{40})/i;

const MIME_MAP = {
  '.mp4': 'video/mp4',
  '.m4v': 'video/mp4',
  '.mkv': 'video/x-matroska',
  '.webm': 'video/webm',
  '.mov': 'video/quicktime',
  '.avi': 'video/x-msvideo',
  '.ts': 'video/mp2t',
  '.m2ts': 'video/mp2t',
};

function findBinary(candidates, fallback) {
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) return p;
    } catch {
      // ignore
    }
  }
  return fallback;
}

const FFMPEG_BIN = findBinary(['/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg'], 'ffmpeg');
const FFPROBE_BIN = findBinary(['/opt/homebrew/bin/ffprobe', '/usr/local/bin/ffprobe'], 'ffprobe');
const IINA_BIN = findBinary(
  ['/opt/homebrew/bin/iina', '/Applications/IINA.app/Contents/MacOS/IINA'],
  null
);
const VLC_BIN = findBinary(
  ['/opt/homebrew/bin/vlc', '/Applications/VLC.app/Contents/MacOS/VLC'],
  null
);

export function loadConfig() {
  try {
    const raw = fs.readFileSync(CONFIG_PATH, 'utf-8');
    return JSON.parse(raw);
  } catch {
    return {};
  }
}

export function isValidHash(hash) {
  return typeof hash === 'string' && HASH_RE.test(hash);
}

export function extractInfoHash(magnet) {
  if (typeof magnet !== 'string' || !magnet.startsWith('magnet:?')) return null;
  const m = magnet.match(MAGNET_HASH_RE);
  return m ? m[1].toLowerCase() : null;
}

export function getMimeType(filename) {
  const ext = path.extname(filename || '').toLowerCase();
  return MIME_MAP[ext] || 'application/octet-stream';
}

export function selectVideoFiles(torrent) {
  const files = torrent.files || [];
  const videos = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    if (VIDEO_EXT_RE.test(f.name)) {
      videos.push({ index: i, name: f.name, length: f.length, file: f });
    }
  }
  return videos;
}

export function pickDefaultVideo(videoEntries, requestedIndex = null) {
  if (!videoEntries.length) return null;
  if (requestedIndex !== null && requestedIndex !== undefined) {
    const exact = videoEntries.find((v) => v.index === Number(requestedIndex));
    if (exact) return exact;
  }
  const nonSamples = videoEntries.filter((v) => !/\bsample\b/i.test(v.name));
  const pool = nonSamples.length ? nonSamples : videoEntries;
  return pool.reduce((best, cur) => (cur.length > best.length ? cur : best), pool[0]);
}

export function computeRecommendedMode({ container, videoCodec, audioCodec }) {
  const ext = (container || '').toLowerCase();
  const vc = (videoCodec || '').toLowerCase();
  const ac = (audioCodec || '').toLowerCase();
  const directContainers = new Set(['.mp4', '.m4v', '.webm']);
  const directVideo = new Set(['h264', 'vp8', 'vp9', 'av1']);
  const directAudio = new Set(['aac', 'mp3', 'opus', 'vorbis', '']);

  if (directContainers.has(ext) && directVideo.has(vc) && directAudio.has(ac)) {
    return 'direct';
  }
  if (vc === 'h264') {
    return 'remux';
  }
  return 'transcode';
}

export function buildFfmpegArgs({ rawUrl, startSec = 0, mode = 'transcode', useSoftware = false }) {
  const safeStart = Number.isFinite(startSec) && startSec > 0 ? startSec : 0;
  const args = [
    '-hide_banner',
    '-loglevel',
    'error',
    '-ss',
    String(Math.floor(safeStart * 100) / 100),
  ];
  if (/^https?:\/\//i.test(rawUrl)) {
    args.push('-reconnect', '1', '-reconnect_streamed', '1', '-reconnect_delay_max', '2');
  }
  args.push('-i', rawUrl, '-map', '0:v:0', '-map', '0:a:0?');

  if (mode === 'remux') {
    args.push('-c:v', 'copy', '-c:a', 'aac', '-ac', '2', '-b:a', '192k');
  } else if (useSoftware) {
    args.push(
      '-c:v',
      'libx264',
      '-preset',
      'ultrafast',
      '-crf',
      '23',
      '-pix_fmt',
      'yuv420p',
      '-c:a',
      'aac',
      '-ac',
      '2',
      '-b:a',
      '192k'
    );
  } else {
    args.push(
      '-c:v',
      'h264_videotoolbox',
      '-b:v',
      '5000k',
      '-vf',
      'format=yuv420p',
      '-c:a',
      'aac',
      '-ac',
      '2',
      '-b:a',
      '192k'
    );
  }

  args.push(
    '-f',
    'mp4',
    '-movflags',
    'frag_keyframe+empty_moov+default_base_moof',
    '-reset_timestamps',
    '1',
    'pipe:1'
  );
  return args;
}

function sendJson(res, status, data, extraHeaders = {}) {
  const payload = JSON.stringify(data);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    ...extraHeaders,
  });
  res.end(payload);
}

function readJsonBody(req, maxBytes = 64 * 1024) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (chunk) => {
      total += chunk.length;
      if (total > maxBytes) {
        req.destroy();
        reject(new Error('Body too large'));
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const text = Buffer.concat(chunks).toString('utf-8');
        resolve(text ? JSON.parse(text) : {});
      } catch {
        reject(new Error('Invalid JSON'));
      }
    });
    req.on('error', reject);
  });
}

function killProcess(proc) {
  if (!proc || proc.killed) return;
  try {
    proc.kill('SIGTERM');
  } catch {
    return;
  }
  const timer = setTimeout(() => {
    try {
      if (!proc.killed && proc.exitCode === null) proc.kill('SIGKILL');
    } catch {
      // ignore
    }
  }, 1500);
  timer.unref?.();
}

function removeDirSafe(dirPath) {
  try {
    fs.rmSync(dirPath, { recursive: true, force: true });
  } catch {
    // ignore
  }
}

export function createStreamServer(options = {}) {
  const cfg = loadConfig();
  const streamCfg = cfg.stream_server || {};
  const host = options.host || process.env.HOST || streamCfg.host || '127.0.0.1';
  const port =
    options.port !== undefined
      ? Number(options.port)
      : process.env.PORT !== undefined
        ? Number(process.env.PORT)
        : Number(streamCfg.port || 8787);
  const idleMinutes = Number(options.idleCleanupMinutes ?? streamCfg.idle_cleanup_minutes ?? 10);
  const tmpRoot = options.tmpRoot || STREAM_TMP_ROOT;

  fs.mkdirSync(tmpRoot, { recursive: true });

  const client = new WebTorrent({ lsd: false, utp: false });
  client.on('error', (err) => {
    console.error('[webtorrent] client error:', err?.message || err);
  });

  // hash -> session object
  const sessions = new Map();
  let boundPort = port;

  const playersAvailable = {
    iina: Boolean(IINA_BIN),
    vlc: Boolean(VLC_BIN),
  };

  function getRawUrl(hash) {
    return `http://${host}:${boundPort}/api/raw/${hash}`;
  }

  function prioritizeHeaders(torrent, file) {
    if (!torrent.pieceLength || !file) return;
    const pieceLength = torrent.pieceLength;
    const fileStartPiece = Math.floor(file.offset / pieceLength);
    const fileEndPiece = Math.floor((file.offset + Math.max(file.length - 1, 0)) / pieceLength);
    const headPieces = Math.min(Math.ceil((2 * 1024 * 1024) / pieceLength), fileEndPiece - fileStartPiece + 1);
    const tailPieces = Math.min(Math.ceil((1 * 1024 * 1024) / pieceLength), fileEndPiece - fileStartPiece + 1);
    try {
      torrent.select(fileStartPiece, fileStartPiece + headPieces - 1, 1);
      torrent.select(Math.max(fileStartPiece, fileEndPiece - tailPieces + 1), fileEndPiece, 1);
    } catch {
      // ignore if torrent already destroyed
    }
  }

  function runProbeOnce(rawUrl, timeoutMs = 18000) {
    return new Promise((resolve) => {
      const proc = spawn(
        FFPROBE_BIN,
        ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', rawUrl],
        { shell: false, stdio: ['ignore', 'pipe', 'pipe'] }
      );
      let stdout = '';
      let stderr = '';
      let settled = false;

      const finish = (result) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(result);
      };

      const timer = setTimeout(() => {
        killProcess(proc);
        finish(null);
      }, timeoutMs);
      timer.unref?.();

      proc.stdout.on('data', (c) => {
        stdout += c.toString('utf-8');
      });
      proc.stderr.on('data', (c) => {
        stderr += c.toString('utf-8');
      });
      proc.on('error', () => finish(null));
      proc.on('close', (code) => {
        if (code !== 0 || !stdout) {
          finish(null);
          return;
        }
        try {
          finish(JSON.parse(stdout));
        } catch {
          finish(null);
        }
      });
    });
  }

  async function probeSessionMedia(hash) {
    const session = sessions.get(hash);
    if (!session || session.stopped || session.probing || !session.selectedFile) return;
    session.probing = true;
    session.probeAttempts = (session.probeAttempts || 0) + 1;

    try {
      const data = await runProbeOnce(getRawUrl(hash));
      if (!sessions.has(hash) || session.stopped) return;
      if (data && Array.isArray(data.streams)) {
        const vStream = data.streams.find((s) => s.codec_type === 'video') || {};
        const aStream = data.streams.find((s) => s.codec_type === 'audio') || {};
        const fmt = data.format || {};
        const duration = Number(fmt.duration || vStream.duration || 0) || 0;
        const container = path.extname(session.selectedFile.name || '').toLowerCase();
        const videoCodec = String(vStream.codec_name || '').toLowerCase();
        const audioCodec = String(aStream.codec_name || '').toLowerCase();
        session.probe = {
          duration,
          videoCodec,
          audioCodec,
          width: Number(vStream.width || 0) || 0,
          height: Number(vStream.height || 0) || 0,
          audioChannels: Number(aStream.channels || 0) || 0,
          container,
          recommendedMode: computeRecommendedMode({ container, videoCodec, audioCodec }),
        };
        session.probeError = null;
        return;
      }
    } finally {
      session.probing = false;
    }

    if (sessions.has(hash) && !session.stopped && session.probeAttempts < 10) {
      const retry = setTimeout(() => {
        probeSessionMedia(hash).catch(() => {});
      }, 3000);
      retry.unref?.();
    }
  }

  function applyFileSelection(session, requestedIndex = null) {
    const videos = selectVideoFiles(session.torrent);
    session.videoFiles = videos.map((v) => ({
      index: v.index,
      name: v.name,
      size: v.length,
    }));
    const picked = pickDefaultVideo(videos, requestedIndex);
    if (!picked) {
      session.state = 'error';
      session.error = 'В торренте не найдено видеофайлов.';
      return;
    }

    for (let i = 0; i < session.torrent.files.length; i++) {
      const f = session.torrent.files[i];
      if (i === picked.index) {
        f.select();
      } else {
        f.deselect();
      }
    }
    session.selectedFile = picked.file;
    session.selectedFileIndex = picked.index;
    session.probe = null;
    session.probeAttempts = 0;
    session.state = 'ready';
    prioritizeHeaders(session.torrent, picked.file);
    probeSessionMedia(session.hash).catch(() => {});
  }

  function getStatusPayload(session) {
    const t = session.torrent;
    const f = session.selectedFile;
    return {
      hash: session.hash,
      state: session.state,
      error: session.error || null,
      title: session.title || t?.name || session.hash,
      name: t?.name || session.title || '',
      fileName: f?.name || '',
      fileSize: f?.length || 0,
      fileIndex: session.selectedFileIndex ?? null,
      videoFiles: session.videoFiles || [],
      numPeers: t?.numPeers || 0,
      downloadSpeed: Math.round(t?.downloadSpeed || 0),
      uploadSpeed: Math.round(t?.uploadSpeed || 0),
      downloaded: Math.round(t?.downloaded || 0),
      progress: Number(((f ? f.progress : t?.progress) || 0).toFixed(4)),
      probing: Boolean(session.probing),
      probe: session.probe || null,
      players: playersAvailable,
    };
  }

  function stopSession(hash) {
    return new Promise((resolve) => {
      const session = sessions.get(hash);
      if (!session) {
        removeDirSafe(path.join(tmpRoot, hash));
        resolve(false);
        return;
      }
      session.stopped = true;
      sessions.delete(hash);
      if (session.activeFfmpeg) {
        killProcess(session.activeFfmpeg);
        session.activeFfmpeg = null;
      }
      const dir = session.tmpDir;
      const done = () => {
        removeDirSafe(dir);
        resolve(true);
      };
      try {
        session.torrent.destroy({ destroyStore: true }, () => done());
        const guard = setTimeout(done, 2500);
        guard.unref?.();
      } catch {
        done();
      }
    });
  }

  const idleTimer = setInterval(() => {
    const maxIdleMs = Math.max(1, idleMinutes) * 60 * 1000;
    const now = Date.now();
    for (const [hash, session] of sessions.entries()) {
      if (now - session.lastActivity > maxIdleMs) {
        console.log(`[cleanup] idle timeout reached for ${hash}, cleaning up.`);
        stopSession(hash).catch(() => {});
      }
    }
  }, 60 * 1000);
  idleTimer.unref?.();

  async function handleStart(req, res) {
    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      return sendJson(res, 400, { error: err.message });
    }
    const magnet = typeof body.magnet === 'string' ? body.magnet.trim() : '';
    const title = typeof body.title === 'string' ? body.title.trim().slice(0, 200) : '';
    const fileIndex =
      body.fileIndex !== undefined && body.fileIndex !== null ? Number(body.fileIndex) : null;

    if (!magnet.startsWith('magnet:?xt=urn:btih:')) {
      return sendJson(res, 400, { error: 'Invalid magnet URI' });
    }
    const hash = extractInfoHash(magnet);
    if (!hash || !isValidHash(hash)) {
      return sendJson(res, 400, { error: 'Magnet URI must contain a 40-char hex infohash' });
    }

    const existing = sessions.get(hash);
    if (existing) {
      existing.lastActivity = Date.now();
      if (title) existing.title = title;
      if (
        fileIndex !== null &&
        existing.state === 'ready' &&
        fileIndex !== existing.selectedFileIndex
      ) {
        if (existing.activeFfmpeg) {
          killProcess(existing.activeFfmpeg);
          existing.activeFfmpeg = null;
        }
        applyFileSelection(existing, fileIndex);
      }
      return sendJson(res, 200, { hash, status: getStatusPayload(existing) });
    }

    const tmpDir = path.join(tmpRoot, hash);
    fs.mkdirSync(tmpDir, { recursive: true });

    const session = {
      hash,
      title,
      tmpDir,
      state: 'metadata',
      error: null,
      torrent: null,
      selectedFile: null,
      selectedFileIndex: null,
      videoFiles: [],
      probe: null,
      probing: false,
      probeAttempts: 0,
      activeFfmpeg: null,
      lastActivity: Date.now(),
      stopped: false,
    };
    sessions.set(hash, session);

    try {
      const torrent = client.add(magnet, { path: tmpDir });
      session.torrent = torrent;

      torrent.on('error', (err) => {
        if (session.stopped) return;
        session.state = 'error';
        session.error = String(err?.message || err);
      });

      if (torrent.ready) {
        applyFileSelection(session, fileIndex);
      } else {
        torrent.once('ready', () => {
          if (session.stopped) return;
          applyFileSelection(session, fileIndex);
        });
      }
    } catch (err) {
      sessions.delete(hash);
      removeDirSafe(tmpDir);
      return sendJson(res, 500, { error: String(err?.message || err) });
    }

    return sendJson(res, 200, { hash, status: getStatusPayload(session) });
  }

  function handleRawStream(req, res, hash) {
    if (!isValidHash(hash)) return sendJson(res, 400, { error: 'Invalid hash' });
    const session = sessions.get(hash);
    if (!session || !session.selectedFile) {
      return sendJson(res, 404, { error: 'Torrent not ready or not found' });
    }
    session.lastActivity = Date.now();

    const file = session.selectedFile;
    const total = file.length;
    const mime = getMimeType(file.name);
    const rangeHeader = req.headers.range;

    let start = 0;
    let end = total - 1;
    let statusCode = 200;

    if (rangeHeader) {
      const m = /^bytes=(\d*)-(\d*)$/.exec(rangeHeader.trim());
      if (!m) {
        res.writeHead(416, { 'Content-Range': `bytes */${total}` });
        return res.end();
      }
      if (m[1] === '' && m[2] !== '') {
        const suffix = Number(m[2]);
        start = Math.max(0, total - suffix);
        end = total - 1;
      } else {
        start = m[1] ? Number(m[1]) : 0;
        end = m[2] ? Math.min(Number(m[2]), total - 1) : total - 1;
      }
      if (Number.isNaN(start) || Number.isNaN(end) || start > end || start >= total) {
        res.writeHead(416, { 'Content-Range': `bytes */${total}` });
        return res.end();
      }
      statusCode = 206;
    }

    const contentLength = end - start + 1;
    const headers = {
      'Content-Type': mime,
      'Accept-Ranges': 'bytes',
      'Content-Length': String(contentLength),
      'Cache-Control': 'no-store',
    };
    if (statusCode === 206) {
      headers['Content-Range'] = `bytes ${start}-${end}/${total}`;
    }

    res.writeHead(statusCode, headers);
    if (req.method === 'HEAD') {
      return res.end();
    }

    const stream = file.createReadStream({ start, end });
    const cleanup = () => {
      try {
        stream.destroy();
      } catch {
        // ignore
      }
    };
    req.on('close', cleanup);
    res.on('close', cleanup);
    stream.on('error', () => {
      if (!res.headersSent) {
        res.writeHead(500);
      }
      res.end();
    });
    stream.pipe(res);
  }

  function handleTranscode(req, res, urlObj, hash) {
    if (!isValidHash(hash)) return sendJson(res, 400, { error: 'Invalid hash' });
    const session = sessions.get(hash);
    if (!session || !session.selectedFile) {
      return sendJson(res, 404, { error: 'Torrent not ready or not found' });
    }
    session.lastActivity = Date.now();

    const startParam = Number(urlObj.searchParams.get('start') || '0');
    const startSec = Number.isFinite(startParam) && startParam >= 0 ? startParam : 0;
    const reqMode = urlObj.searchParams.get('mode');
    const mode = reqMode === 'remux' ? 'remux' : 'transcode';

    if (session.activeFfmpeg) {
      killProcess(session.activeFfmpeg);
      session.activeFfmpeg = null;
    }

    let clientClosed = false;
    let headersSent = false;

    const launch = (useSoftware) => {
      if (clientClosed || session.stopped) return;
      const args = buildFfmpegArgs({
        rawUrl: getRawUrl(hash),
        startSec,
        mode,
        useSoftware,
      });

      const proc = spawn(FFMPEG_BIN, args, {
        shell: false,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      session.activeFfmpeg = proc;

      let sentAny = false;
      let stderrBuf = '';

      proc.stderr.on('data', (chunk) => {
        if (stderrBuf.length < 4096) stderrBuf += chunk.toString('utf-8');
      });

      proc.stdout.on('data', (chunk) => {
        if (clientClosed || session.stopped) {
          killProcess(proc);
          return;
        }
        session.lastActivity = Date.now();
        if (!headersSent) {
          headersSent = true;
          res.writeHead(200, {
            'Content-Type': 'video/mp4',
            'Cache-Control': 'no-store',
          });
        }
        sentAny = true;
        if (!res.write(chunk)) {
          proc.stdout.pause();
          res.once('drain', () => proc.stdout.resume());
        }
      });

      proc.on('error', (err) => {
        if (session.activeFfmpeg === proc) session.activeFfmpeg = null;
        if (clientClosed) return;
        if (mode === 'transcode' && !useSoftware && !sentAny) {
          launch(true);
          return;
        }
        if (!headersSent) {
          sendJson(res, 502, { error: `ffmpeg spawn error: ${err.message}` });
        } else {
          res.end();
        }
      });

      proc.on('close', (code) => {
        if (session.activeFfmpeg === proc) session.activeFfmpeg = null;
        if (clientClosed) return;
        if (code !== 0 && mode === 'transcode' && !useSoftware && !sentAny) {
          console.warn(`[ffmpeg] h264_videotoolbox failed, falling back to libx264: ${stderrBuf.trim()}`);
          launch(true);
          return;
        }
        if (!headersSent) {
          sendJson(res, 502, {
            error: `ffmpeg exited with code ${code}`,
            details: stderrBuf.trim().slice(0, 500),
          });
        } else {
          res.end();
        }
      });
    };

    const onClose = () => {
      clientClosed = true;
      if (session.activeFfmpeg) {
        killProcess(session.activeFfmpeg);
        session.activeFfmpeg = null;
      }
    };
    req.on('close', onClose);
    res.on('close', onClose);

    launch(false);
  }

  async function handleOpenPlayer(req, res, hash) {
    if (!isValidHash(hash)) return sendJson(res, 400, { error: 'Invalid hash' });
    const session = sessions.get(hash);
    if (!session || !session.selectedFile) {
      return sendJson(res, 404, { error: 'Torrent not ready or not found' });
    }
    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      return sendJson(res, 400, { error: err.message });
    }
    const player = body.player;
    let bin = null;
    if (player === 'iina') bin = IINA_BIN;
    else if (player === 'vlc') bin = VLC_BIN;
    else return sendJson(res, 400, { error: 'Unsupported player' });

    if (!bin) return sendJson(res, 404, { error: `${player} is not installed` });

    session.lastActivity = Date.now();
    const rawUrl = getRawUrl(hash);
    const proc = spawn(bin, [rawUrl], {
      shell: false,
      detached: true,
      stdio: 'ignore',
    });
    proc.unref();
    return sendJson(res, 200, { ok: true, player, url: rawUrl });
  }

  const server = http.createServer(async (req, res) => {
    try {
      const urlObj = new URL(req.url || '/', `http://${host}:${boundPort}`);
      const p = urlObj.pathname;

      if (p === '/api/health' && req.method === 'GET') {
        return sendJson(
          res,
          200,
          {
            ok: true,
            host,
            port: boundPort,
            activeTorrents: sessions.size,
            players: playersAvailable,
          },
          { 'Access-Control-Allow-Origin': '*' }
        );
      }

      if (p === '/' && req.method === 'GET') {
        if (!fs.existsSync(REPORT_PATH)) {
          res.writeHead(404, { 'Content-Type': 'text/html; charset=utf-8' });
          return res.end('<h1>report.html не найден</h1><p>Сначала запустите <code>python3 analyze.py</code></p>');
        }
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        return fs.createReadStream(REPORT_PATH).pipe(res);
      }

      if (p === '/watch' && req.method === 'GET') {
        if (!fs.existsSync(PLAYER_PATH)) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          return res.end('player.html not found');
        }
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        return fs.createReadStream(PLAYER_PATH).pipe(res);
      }

      if (p === '/api/start' && req.method === 'POST') {
        return await handleStart(req, res);
      }

      const statusMatch = p.match(/^\/api\/status\/([^/]+)$/);
      if (statusMatch && req.method === 'GET') {
        const hash = statusMatch[1].toLowerCase();
        if (!isValidHash(hash)) return sendJson(res, 400, { error: 'Invalid hash' });
        const session = sessions.get(hash);
        if (!session) return sendJson(res, 404, { error: 'Session not found' });
        session.lastActivity = Date.now();
        return sendJson(res, 200, getStatusPayload(session));
      }

      const rawMatch = p.match(/^\/api\/raw\/([^/]+)$/);
      if (rawMatch && (req.method === 'GET' || req.method === 'HEAD')) {
        return handleRawStream(req, res, rawMatch[1].toLowerCase());
      }

      const transcodeMatch = p.match(/^\/api\/transcode\/([^/]+)$/);
      if (transcodeMatch && req.method === 'GET') {
        return handleTranscode(req, res, urlObj, transcodeMatch[1].toLowerCase());
      }

      const openMatch = p.match(/^\/api\/open-player\/([^/]+)$/);
      if (openMatch && req.method === 'POST') {
        return await handleOpenPlayer(req, res, openMatch[1].toLowerCase());
      }

      const stopMatch = p.match(/^\/api\/stop\/([^/]+)$/);
      if (stopMatch && req.method === 'POST') {
        const hash = stopMatch[1].toLowerCase();
        if (!isValidHash(hash)) return sendJson(res, 400, { error: 'Invalid hash' });
        const removed = await stopSession(hash);
        return sendJson(res, 200, { ok: true, removed });
      }

      if (p === '/api/shutdown' && req.method === 'POST') {
        sendJson(res, 200, { ok: true });
        setImmediate(() => {
          if (typeof options.onShutdownRequest === 'function') {
            options.onShutdownRequest();
          } else {
            shutdown().catch(() => {});
          }
        });
        return;
      }

      return sendJson(res, 404, { error: 'Not found' });
    } catch (err) {
      if (!res.headersSent) {
        sendJson(res, 500, { error: String(err?.message || err) });
      } else {
        res.end();
      }
    }
  });

  async function shutdown() {
    clearInterval(idleTimer);
    const hashes = [...sessions.keys()];
    await Promise.all(hashes.map((h) => stopSession(h)));
    await new Promise((resolve) => {
      try {
        client.destroy(() => resolve());
      } catch {
        resolve();
      }
    });
    await new Promise((resolve) => server.close(() => resolve()));
    removeDirSafe(tmpRoot);
  }

  function listen() {
    return new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, host, () => {
        const addr = server.address();
        boundPort = typeof addr === 'object' && addr ? addr.port : port;
        resolve({ host, port: boundPort });
      });
    });
  }

  return { server, client, sessions, listen, shutdown, getRawUrl, stopSession };
}

if (process.argv[1] && path.resolve(process.argv[1]) === __filename) {
  let shuttingDown = false;
  let app;

  const gracefulExit = async () => {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log('\n[lime-tor] Shutting down...');
    try {
      await app?.shutdown();
    } finally {
      process.exit(0);
    }
  };

  app = createStreamServer({ onShutdownRequest: gracefulExit });
  app
    .listen()
    .then(({ host, port }) => {
      console.log(`[lime-tor] Stream server listening at http://${host}:${port}/`);
    })
    .catch((err) => {
      console.error('[lime-tor] Failed to start server:', err);
      process.exit(1);
    });

  process.on('SIGINT', gracefulExit);
  process.on('SIGTERM', gracefulExit);
}
