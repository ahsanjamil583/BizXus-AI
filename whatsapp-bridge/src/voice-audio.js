// Voice-note portions adapted from the user-supplied ZIP's src/audio.js.
// Retains this project's Baileys package. No VoIP fork, calling patch or chatbot.
import { downloadMediaMessage } from 'baileys';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import process from 'node:process';
import { Worker } from 'node:worker_threads';

export const MAX_AUDIO_BYTES = 10 * 1024 * 1024;
export const MAX_AUDIO_SECONDS = 120;

export function extractAudioMessage(content) {
  let current = content;
  for (let depth = 0; current && depth < 5; depth += 1) {
    if (current.audioMessage) return current.audioMessage;
    current = current.ephemeralMessage?.message || current.viewOnceMessage?.message ||
      current.viewOnceMessageV2?.message || current.documentWithCaptionMessage?.message;
  }
  return null;
}

export async function downloadVoiceBuffer(socket, message, logger, { timeoutMs = 30000, download = downloadMediaMessage } = {}) {
  const audio = extractAudioMessage(message.message);
  if (!audio) throw new Error('No voice audio found');
  const declaredSize = Number(audio.fileLength?.toString() || 0);
  if (declaredSize > MAX_AUDIO_BYTES || Number(audio.seconds || 0) > MAX_AUDIO_SECONDS) {
    throw new Error('Voice note exceeds two minutes or 10MB');
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let stream;
  try {
    // Stream decrypted media so a false fileLength cannot force an unbounded buffer.
    const downloading = Promise.resolve(download({ ...message, message: { audioMessage: audio } }, 'stream',
      { options: { signal: controller.signal, timeout: timeoutMs } },
      { logger, ...(socket.updateMediaMessage ? { reuploadRequest: (value) => socket.updateMediaMessage(value) } : {}) }))
      .then((result) => { if (controller.signal.aborted) result.destroy(); return result; });
    stream = await Promise.race([downloading, new Promise((_, reject) => {
      controller.signal.addEventListener('abort', () => reject(new Error('Voice download timed out')), { once: true });
    })]);
    controller.signal.addEventListener('abort', () => stream.destroy(new Error('Voice download timed out')), { once: true });
    if (controller.signal.aborted) throw new Error('Voice download timed out');
    const chunks = [];
    let size = 0;
    for await (const chunk of stream) {
      size += chunk.length;
      if (size > MAX_AUDIO_BYTES) throw new Error('Voice note exceeds 10MB');
      chunks.push(chunk);
    }
    if (!size) throw new Error('Empty voice note');
    return Buffer.concat(chunks);
  } finally { clearTimeout(timer); stream?.destroy(); }
}

export async function ffmpegPath() {
  if (process.env.FFMPEG_PATH?.trim()) return process.env.FFMPEG_PATH.trim();
  const installer = await import('@ffmpeg-installer/ffmpeg');
  return installer.default.path;
}

export async function convertToOpus(input, { timeoutMs = 20000, executable, maxBytes = 4 * 1024 * 1024 } = {}) {
  const binary = executable || await ffmpegPath();
  return new Promise((resolve, reject) => {
    const child = spawn(binary, ['-hide_banner', '-loglevel', 'error', '-i', 'pipe:0', '-vn', '-ac', '1',
      '-ar', '24000', '-c:a', 'libopus', '-b:a', '32k', '-f', 'ogg', 'pipe:1'],
    { shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
    const chunks = [];
    let size = 0;
    let settled = false;
    const finish = (error) => {
      if (settled) return;
      settled = true; clearTimeout(timer);
      if (error) { child.kill(); reject(error); }
      else {
        const data = Buffer.concat(chunks);
        if (!data.length || !data.subarray(0, 4).equals(Buffer.from('OggS'))) reject(new Error('Invalid converted voice audio'));
        else resolve(data);
      }
    };
    const timer = setTimeout(() => finish(new Error('Voice conversion timed out')), timeoutMs);
    child.stdout.on('data', (part) => {
      size += part.length;
      if (size > maxBytes) finish(new Error('Voice output exceeded its size limit'));
      else chunks.push(part);
    });
    // Drain stderr without logging untrusted media contents or local paths.
    child.stderr.resume(); child.stdin.on('error', () => {});
    child.on('error', () => finish(new Error('FFmpeg is unavailable; check FFMPEG_PATH or install bridge dependencies')));
    child.on('close', (code) => finish(code === 0 ? null : new Error('Voice audio conversion failed')));
    child.stdin.end(input);
  });
}

export function speechVoice(text, language = '', configured = '') {
  if (configured) return configured;
  // Choose based on the actual spoken script, not the input language alone.
  if (/\p{Script=Arabic}/u.test(text)) return 'ur-PK-UzmaNeural';
  if (/\p{Script=Devanagari}/u.test(text)) return 'hi-IN-SwaraNeural';
  return 'en-US-AriaNeural';
}

export function speechChunks(text, maxLength = 1200) {
  const cleaned = String(text || '').replace(/[*_`#>|]/g, '').replace(/\s+/g, ' ').trim();
  const parts = [];
  let remaining = cleaned;
  while (remaining.length > maxLength) {
    const split = remaining.lastIndexOf(' ', maxLength);
    const end = split > maxLength / 2 ? split : maxLength;
    parts.push(remaining.slice(0, end)); remaining = remaining.slice(end).trim();
  }
  if (remaining) parts.push(remaining);
  return parts;
}

export async function synthesizeEdge(text, { voice, timeoutMs = 20000 } = {}) {
  // Isolate the archive's SDK stream: an unresolved WebSocket handshake must not
  // leak sockets or block the bridge after its deadline has expired.
  const worker = new Worker(new URL('./voice-edge-worker.js', import.meta.url), {
    workerData: { text, voice: voice || speechVoice(text), timeoutMs }, stdout: true, stderr: true,
  });
  worker.stdout.resume(); worker.stderr.resume();
  let timer;
  try {
    const mp3 = await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('Speech synthesis timed out')), timeoutMs);
      worker.once('message', (message) => {
        if (message.error) reject(new Error('Speech service unavailable'));
        else resolve(Buffer.from(message.audio));
      });
      worker.once('error', () => reject(new Error('Speech service unavailable')));
      worker.once('exit', (code) => { if (code !== 0) reject(new Error('Speech worker stopped')); });
    });
    return await convertToOpus(mp3, { timeoutMs });
  } finally { clearTimeout(timer); await worker.terminate(); }
}

export async function synthesizeWindows(text, { timeoutMs = 20000 } = {}) {
  if (process.platform !== 'win32') throw new Error('Local Windows speech is unavailable');
  const directory = await mkdtemp(path.join(os.tmpdir(), 'bizxus-voice-'));
  try {
    const wav = path.join(directory, 'reply.wav');
    const script = ["$ErrorActionPreference='Stop'", 'Add-Type -AssemblyName System.Speech',
      '$speaker=New-Object System.Speech.Synthesis.SpeechSynthesizer',
      'try { $speaker.SetOutputToWaveFile($env:BIZXUS_VOICE_OUTPUT); $speaker.Speak([Console]::In.ReadToEnd()) } finally { $speaker.Dispose() }'].join('\n');
    await new Promise((resolve, reject) => {
      const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')],
        { shell: false, windowsHide: true, env: { ...process.env, BIZXUS_VOICE_OUTPUT: wav }, stdio: ['pipe', 'ignore', 'ignore'] });
      const timer = setTimeout(() => { child.kill(); reject(new Error('Local speech synthesis timed out')); }, timeoutMs);
      child.on('error', () => { clearTimeout(timer); reject(new Error('Local speech synthesis unavailable')); });
      child.on('close', (code) => { clearTimeout(timer); if (code === 0) resolve(); else reject(new Error('Local speech synthesis failed')); });
      child.stdin.on('error', () => {}); child.stdin.end(text);
    });
    return await convertToOpus(await readFile(wav), { timeoutMs });
  } finally {
    // Only the freshly created OS-temp directory above can be removed.
    if (path.dirname(directory) === os.tmpdir() && path.basename(directory).startsWith('bizxus-voice-')) {
      await rm(directory, { recursive: true, force: true });
    }
  }
}

export async function synthesizeVoice(text, options = {}) {
  const provider = process.env.VOICE_TTS_PROVIDER || 'auto';
  if (provider === 'windows') return synthesizeWindows(text, options);
  if (provider === 'multilingual') return synthesizeMultilingual(text, options);
  const nonLatin = /[\p{Script=Arabic}\p{Script=Devanagari}]/u.test(text);
  if (provider === 'auto') {
    try { return await synthesizeMultilingual(text, options); } catch { /* Try archive's Edge adapter. */ }
  }
  try { return await synthesizeEdge(text, options); }
  catch (error) {
    // Never turn an Urdu reply into English phonetics with an English-only SAPI voice.
    if (process.platform === 'win32' && !nonLatin) return synthesizeWindows(text, options);
    throw error;
  }
}

// The ZIP's keyless multilingual speech adapter; full reply is chunked, never clipped.
export async function synthesizeMultilingual(text, { timeoutMs = 20000 } = {}) {
  const language = /\p{Script=Arabic}/u.test(text) ? 'ur' : /\p{Script=Devanagari}/u.test(text) ? 'hi' : 'en';
  const signal = AbortSignal.timeout(timeoutMs);
  const parts = [];
  for (const chunk of speechChunks(text, 180)) {
    const url = new URL('https://translate.google.com/translate_tts');
    url.search = new URLSearchParams({ ie: 'UTF-8', client: 'tw-ob', tl: language, q: chunk });
    const response = await fetch(url, { signal, headers: { 'User-Agent': 'Mozilla/5.0' } });
    if (!response.ok) throw new Error('Multilingual speech is unavailable');
    const data = Buffer.from(await response.arrayBuffer());
    if (!data.length || data.length > MAX_AUDIO_BYTES) throw new Error('Invalid multilingual speech audio');
    parts.push(data);
  }
  return convertToOpus(Buffer.concat(parts), { timeoutMs });
}
