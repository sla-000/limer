import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  buildFfmpegArgs,
  computeRecommendedMode,
  createStreamServer,
  extractInfoHash,
  isValidHash,
} from './index.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPORT_PATH = path.resolve(__dirname, '..', 'report.html');

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function findFfmpeg() {
  for (const p of ['/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg', 'ffmpeg']) {
    if (p === 'ffmpeg' || fs.existsSync(p)) return p;
  }
  return 'ffmpeg';
}

async function runFfmpegCheck(ffmpegBin, inputPath, useSoftware = false) {
  const args = buildFfmpegArgs({
    rawUrl: inputPath,
    startSec: 0.5,
    mode: 'transcode',
    useSoftware,
  });
  return new Promise((resolve, reject) => {
    const proc = spawn(ffmpegBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    const chunks = [];
    let stderr = '';
    proc.stdout.on('data', (c) => chunks.push(c));
    proc.stderr.on('data', (c) => (stderr += c.toString('utf-8')));
    proc.on('error', reject);
    proc.on('close', (code) => {
      if (code !== 0) reject(new Error(`ffmpeg exited ${code}: ${stderr}`));
      else resolve(Buffer.concat(chunks));
    });
  });
}

async function testHelpers() {
  assert.equal(isValidHash('b431a12d1da61a6841dee820c776eb98e6e16e99'), true);
  assert.equal(isValidHash('invalid'), false);
  assert.equal(
    extractInfoHash('magnet:?xt=urn:btih:B431A12D1DA61A6841DEE820C776EB98E6E16E99&dn=Test'),
    'b431a12d1da61a6841dee820c776eb98e6e16e99'
  );
  assert.equal(
    computeRecommendedMode({ container: '.mp4', videoCodec: 'h264', audioCodec: 'aac' }),
    'direct'
  );
  assert.equal(
    computeRecommendedMode({ container: '.mkv', videoCodec: 'h264', audioCodec: 'ac3' }),
    'remux'
  );
  assert.equal(
    computeRecommendedMode({ container: '.mkv', videoCodec: 'hevc', audioCodec: 'eac3' }),
    'transcode'
  );
  console.log('[PASS] helpers');
}

async function testSyntheticTranscode() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'limetor-fftest-'));
  const mkvPath = path.join(tmpDir, 'sample.mkv');
  const ffmpegBin = findFfmpeg();
  try {
    // Generate 2s HEVC + AC3 MKV (common modern release format)
    execFileSync(ffmpegBin, [
      '-hide_banner',
      '-loglevel',
      'error',
      '-y',
      '-f',
      'lavfi',
      '-i',
      'testsrc=duration=2:size=320x180:rate=24',
      '-f',
      'lavfi',
      '-i',
      'sine=frequency=440:duration=2',
      '-c:v',
      'hevc_videotoolbox',
      '-c:a',
      'ac3',
      mkvPath,
    ]);

    let out;
    try {
      out = await runFfmpegCheck(ffmpegBin, mkvPath, false);
      console.log(`[PASS] synthetic HEVC+AC3 transcode (h264_videotoolbox): ${out.length} bytes`);
    } catch (err) {
      console.warn(`[WARN] h264_videotoolbox failed, trying libx264: ${err.message}`);
      out = await runFfmpegCheck(ffmpegBin, mkvPath, true);
      console.log(`[PASS] synthetic HEVC+AC3 transcode (libx264): ${out.length} bytes`);
    }

    assert.ok(out.length > 1000, 'Expected substantial fragmented MP4 output');
    assert.ok(out.includes(Buffer.from('ftyp')), 'Missing ftyp atom');
    assert.ok(out.includes(Buffer.from('moov')), 'Missing moov atom');
    assert.ok(out.includes(Buffer.from('moof')), 'Missing moof atom');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

async function readFirstBytes(url, maxBytes = 65536, timeoutMs = 25000, headers = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { signal: controller.signal, headers });
    const reader = resp.body.getReader();
    const chunks = [];
    let total = 0;
    while (total < maxBytes) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(Buffer.from(value));
      total += value.length;
    }
    controller.abort();
    return { status: resp.status, headers: resp.headers, data: Buffer.concat(chunks) };
  } finally {
    clearTimeout(timer);
  }
}

async function testServerAndLiveTorrent() {
  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'limetor-srvtest-'));
  const app = createStreamServer({ host: '127.0.0.1', port: 0, tmpRoot, idleCleanupMinutes: 5 });
  const { host, port } = await app.listen();
  const baseUrl = `http://${host}:${port}`;

  try {
    // 1. Health & pages & validation
    const health = await fetch(`${baseUrl}/api/health`);
    assert.equal(health.status, 200);
    const hJson = await health.json();
    assert.equal(hJson.ok, true);
    assert.equal(hJson.port, port);

    const watch = await fetch(`${baseUrl}/watch`);
    assert.equal(watch.status, 200);
    const watchText = await watch.text();
    assert.ok(watchText.includes('seek-bar'), 'player.html missing seek-bar');

    if (fs.existsSync(REPORT_PATH)) {
      const rootResp = await fetch(`${baseUrl}/`);
      assert.equal(rootResp.status, 200);
    }

    const badHash = await fetch(`${baseUrl}/api/raw/not-a-hash`);
    assert.equal(badHash.status, 400);

    const missingHash = await fetch(`${baseUrl}/api/raw/${'0'.repeat(40)}`);
    assert.equal(missingHash.status, 404);
    console.log(`[PASS] HTTP endpoints & validation on ${baseUrl}`);

    // 2. Live BitTorrent streaming & seeking test using a real magnet from report.html
    if (!fs.existsSync(REPORT_PATH)) {
      console.log('[SKIP] report.html not found, skipping live magnet test');
      return;
    }
    const reportHtml = fs.readFileSync(REPORT_PATH, 'utf-8');
    // Pick a high-seeder magnet link
    const magnetMatches = [...reportHtml.matchAll(/href="(magnet:\?xt=urn:btih:[0-9A-Fa-f]{40}[^"]*)"/g)];
    if (!magnetMatches.length) {
      console.log('[SKIP] No magnets found in report.html');
      return;
    }
    const magnet = magnetMatches[0][1].replaceAll('&amp;', '&');
    console.log('[INFO] Starting live BitTorrent stream test...');

    const startResp = await fetch(`${baseUrl}/api/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ magnet, title: 'Live Test' }),
    });
    assert.equal(startResp.status, 200);
    const { hash } = await startResp.json();
    assert.ok(isValidHash(hash));

    let status = null;
    const deadline = Date.now() + 45000;
    while (Date.now() < deadline) {
      const sr = await fetch(`${baseUrl}/api/status/${hash}`);
      status = await sr.json();
      if (status.state === 'ready' && status.probe && status.probe.duration > 0) break;
      await sleep(1500);
    }

    console.log(
      `[INFO] Swarm state=${status?.state}, peers=${status?.numPeers}, speed=${((status?.downloadSpeed || 0) / 1024).toFixed(0)}KB/s, file=${status?.fileName}, probe=${JSON.stringify(status?.probe)}`
    );

    if (status?.state === 'ready' && status.fileSize > 1024 * 1024) {
      // Mid-file HTTP Range request (50% seek!)
      const mid = Math.floor(status.fileSize / 2);
      const rangeResp = await readFirstBytes(`${baseUrl}/api/raw/${hash}`, 4096, 25000, {
        Range: `bytes=${mid}-${mid + 65535}`,
      });
      assert.equal(rangeResp.status, 206, `Expected 206, got ${rangeResp.status}`);
      assert.ok(rangeResp.data.length > 0, 'Expected bytes from mid-file Range request');
      console.log(`[PASS] Mid-file Range seek (50%): status=206, bytes=${rangeResp.data.length}`);

      // Transcode seek test at 60s
      if (status.probe && status.probe.duration > 90) {
        const mode = status.probe.recommendedMode === 'remux' ? 'remux' : 'transcode';
        const tcResp = await readFirstBytes(
          `${baseUrl}/api/transcode/${hash}?start=60&mode=${mode}`,
          16384,
          30000
        );
        assert.equal(tcResp.status, 200, `Expected 200 from transcode, got ${tcResp.status}`);
        assert.ok(tcResp.data.includes(Buffer.from('ftyp')), 'Transcode output missing ftyp atom');
        console.log(`[PASS] Live /api/transcode seek (start=60, mode=${mode}): bytes=${tcResp.data.length}`);
      }
    } else {
      console.warn('[WARN] Torrent did not reach ready+probe within 45s (network/swarm dependent).');
    }

    // Cleanup via /api/stop
    const stopResp = await fetch(`${baseUrl}/api/stop/${hash}`, { method: 'POST' });
    assert.equal(stopResp.status, 200);
    await sleep(300);
    assert.equal(fs.existsSync(path.join(tmpRoot, hash)), false, 'Temp dir should be deleted after stop');
    console.log('[PASS] /api/stop cleanup verified');
  } finally {
    await app.shutdown();
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
}

async function main() {
  await testHelpers();
  await testSyntheticTranscode();
  await testServerAndLiveTorrent();
  console.log('\nAll server tests finished.');
}

main().catch((err) => {
  console.error('[FAIL]', err);
  process.exit(1);
});
