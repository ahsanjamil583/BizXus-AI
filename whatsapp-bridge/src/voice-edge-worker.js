// ZIP's Edge audio-stream collector, isolated so provider deadlines close sockets.
import { parentPort, workerData } from 'node:worker_threads';
import { Communicate } from 'edge-tts-universal';

try {
  const communicate = new Communicate(workerData.text, { voice: workerData.voice,
    connectionTimeout: Math.min(workerData.timeoutMs, 10000) });
  const chunks = [];
  let size = 0;
  for await (const chunk of communicate.stream()) {
    if (chunk.type !== 'audio' || !chunk.data) continue;
    size += chunk.data.length;
    if (size > 10 * 1024 * 1024) throw new Error('Audio too large');
    chunks.push(chunk.data);
  }
  if (!size) throw new Error('No audio');
  parentPort.postMessage({ audio: Buffer.concat(chunks) });
} catch {
  parentPort.postMessage({ error: true });
}
