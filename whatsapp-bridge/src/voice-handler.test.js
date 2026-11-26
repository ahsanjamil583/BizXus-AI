import test from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { downloadVoiceBuffer, extractAudioMessage, speechChunks, speechVoice, convertToOpus, synthesizeEdge } from './voice-audio.js';
import { handleVoiceNote, transcribeViaBackend } from './voice-handler.js';

function fixture(overrides = {}) {
  const sends = []; const replies = []; const presence = [];
  const params = { socket: { sendMessage: async (...args) => sends.push(args), sendPresenceUpdate: async (...args) => presence.push(args) },
    message: { key: { remoteJid: 'test@s.whatsapp.net', id: 'voice-test-id' }, message: { audioMessage: { seconds: 2 } } },
    customerPhone: '+923001111111', customerName: 'Synthetic customer', rawPayload: { chatId: 'test' },
    download: async () => Buffer.from('OggS-test'), transcribe: async () => ({ text: 'What do you sell?', language: 'english' }),
    requestReply: async (payload) => { replies.push(payload); return { reply: 'We sell synthetic widgets at PKR 100.' }; },
    synthesize: async () => Buffer.from('OggS-response'), ...overrides };
  return { params, sends, replies, presence };
}

test('voice goes through the existing tenant reply callback and is sent as native PTT', async () => {
  const f = fixture(); await handleVoiceNote(f.params);
  assert.equal(f.replies.length, 1); assert.equal(f.replies[0].messageText, 'What do you sell?');
  assert.equal(f.replies[0].providerMessageId, 'voice-test-id'); assert.equal(f.replies[0].rawPayload.inputType, 'voice');
  assert.equal(f.sends.length, 1); assert.equal(f.sends[0][1].ptt, true);
  assert.equal(f.sends[0][1].mimetype, 'audio/ogg; codecs=opus'); assert.equal(f.presence.at(-1)[0], 'paused');
});

test('plain text is left to the original text handler', async () => {
  const f = fixture({ message: { key: {}, message: { conversation: 'Hello' } } });
  assert.equal(await handleVoiceNote(f.params), false); assert.equal(f.sends.length, 0); assert.equal(f.replies.length, 0);
});

test('voice diagnostics identify a blocked transcription without exposing message contents', async () => {
  const stages = [];
  const f = fixture({ onStage: (...args) => stages.push(args), transcribe: async () => {
    throw Object.assign(new Error('sensitive provider details must stay private'), { status: 403 });
  } });
  await handleVoiceNote(f.params);
  assert.deepEqual(stages, [['download'], ['transcription'], ['transcription-failed', 403]]);
  assert.equal(f.sends.length, 0);
});

test('voice diagnostics confirm progress through actual PTT delivery callback', async () => {
  const stages = [];
  const f = fixture({ onStage: (stage) => stages.push(stage) });
  await handleVoiceNote(f.params);
  assert.deepEqual(stages, ['download', 'transcription', 'business-reply', 'speech-generation', 'sending-voice', 'voice-sent']);
  assert.equal(f.sends[0][1].ptt, true);
});

test('ephemeral/view-once audio is recognized without changing the quoted original', () => {
  const audio = { seconds: 3 };
  assert.equal(extractAudioMessage({ ephemeralMessage: { message: { viewOnceMessageV2: { message: { audioMessage: audio } } } } }), audio);
  assert.equal(extractAudioMessage({ conversation: 'Hello' }), null);
});

test('transcription failure falls back once and never calls the business agent', async () => {
  const f = fixture({ transcribe: async () => { throw new Error('unavailable'); } }); await handleVoiceNote(f.params);
  assert.equal(f.replies.length, 0); assert.equal(f.sends.length, 1); assert.match(f.sends[0][1].text, /could not understand/);
});

test('revoked credentials and disabled agents do not send unsolicited fallbacks', async () => {
  for (const status of [401, 403]) {
    const f = fixture({ transcribe: async () => { throw Object.assign(new Error('disabled'), { status }); } });
    await handleVoiceNote(f.params); assert.equal(f.sends.length, 0); assert.equal(f.replies.length, 0);
  }
});

test('empty reply preserves human-handoff/auto-reply/dedup gates', async () => {
  const f = fixture({ requestReply: async () => ({ reply: '' }) }); await handleVoiceNote(f.params); assert.equal(f.sends.length, 0);
});

test('TTS failure sends the original answer as text without rerunning the agent', async () => {
  const f = fixture({ synthesize: async () => { throw new Error('speech down'); } }); await handleVoiceNote(f.params);
  assert.equal(f.replies.length, 1); assert.equal(f.sends.length, 1); assert.equal(f.sends[0][1].text, 'We sell synthetic widgets at PKR 100.');
});

test('text-only voice mode transcribes but never synthesizes', async () => {
  const f = fixture({ replyMode: 'never', synthesize: async () => assert.fail('TTS should not run') });
  await handleVoiceNote(f.params); assert.equal(f.sends[0][1].text, 'We sell synthetic widgets at PKR 100.'); assert.equal(f.replies[0].voiceLanguage, '');
});

test('voice checkout replies also deliver a tappable payment link', async () => {
  const reply = 'Order created. Complete Stripe Test payment: https://checkout.stripe.com/c/pay/synthetic-session';
  const f = fixture({ alsoSendText: false, requestReply: async () => ({ reply }) });
  await handleVoiceNote(f.params);
  assert.equal(f.sends[0][1].ptt, true);
  assert.equal(f.sends[1][1].text, reply);
});

test('spoken script is used while optional text copy preserves the original answer', async () => {
  let spoken;
  const f = fixture({ alsoSendText: true, requestReply: async () => ({ reply: 'Aap ki price 100 hai.', speechText: 'آپ کی قیمت 100 ہے۔' }),
    synthesize: async (text, options) => { spoken = { text, options }; return Buffer.from('OggS'); } });
  await handleVoiceNote(f.params); assert.match(spoken.text, /100/); assert.equal(spoken.options.voice, 'ur-PK-UzmaNeural');
  assert.equal(f.sends.length, 2); assert.equal(f.sends[1][1].text, 'Aap ki price 100 hai.');
});

test('long replies are chunked without silently discarding their ending', async () => {
  const reply = 'A synthetic sentence. '.repeat(160) + 'Final price PKR 150.';
  const chunks = speechChunks(reply);
  assert.ok(chunks.length > 1); assert.ok(chunks.every((part) => part.length <= 1200));
  assert.ok(chunks.join(' ').endsWith('Final price PKR 150.'));
  const f = fixture({ requestReply: async () => ({ reply }) }); await handleVoiceNote(f.params); assert.equal(f.sends.length, chunks.length);
});

test('send failures are not retried and do not rerun transactional business actions', async () => {
  const f = fixture(); let attempts = 0;
  f.params.socket.sendMessage = async () => { attempts++; throw new Error('uncertain delivery'); };
  await assert.rejects(handleVoiceNote(f.params)); assert.equal(attempts, 1); assert.equal(f.replies.length, 1);
});

test('reconnected sockets do not send a stale reply', async () => {
  let current = true; const f = fixture({ isCurrent: () => current, transcribe: async () => { current = false; return { text: 'Hello' }; } });
  await handleVoiceNote(f.params); assert.equal(f.sends.length, 0); assert.equal(f.replies.length, 0);
});

test('download bounds reject long, oversized, empty and falsely sized streams', async () => {
  const logger = {}; const base = { key: {}, message: { audioMessage: { seconds: 121 } } };
  await assert.rejects(downloadVoiceBuffer({}, base, logger), /two minutes/);
  base.message.audioMessage = { fileLength: 10 * 1024 * 1024 + 1 };
  await assert.rejects(downloadVoiceBuffer({}, base, logger), /10MB/);
  base.message.audioMessage = { fileLength: 1 };
  await assert.rejects(downloadVoiceBuffer({}, base, logger, { download: async () => Readable.from([Buffer.alloc(10 * 1024 * 1024 + 1)]) }), /10MB/);
  await assert.rejects(downloadVoiceBuffer({}, base, logger, { download: async () => Readable.from([]) }), /Empty/);
});

test('the STT request uses the correct tenant token and never needs a Groq key in Node', async () => {
  const result = await transcribeViaBackend({ apiBaseUrl: 'http://backend/api/v1', tenantId: 'tenant-a', bridgeToken: 'fake-tenant-token', audio: Buffer.from('OggS'),
    fetchImpl: async (url, config) => {
      assert.equal(url, 'http://backend/api/v1/whatsapp/bridge/transcribe'); assert.equal(config.headers['X-BizXus-Bridge-Token'], 'fake-tenant-token');
      assert.equal(config.body.get('tenantId'), 'tenant-a'); assert.equal(config.body.get('file').size, 4);
      return { ok: true, json: async () => ({ data: { text: 'hello' } }) };
    } });
  assert.equal(result.text, 'hello');
});

test('script detection uses English, Urdu and Hindi voices and supports an explicit voice', () => {
  assert.equal(speechVoice('Hello'), 'en-US-AriaNeural'); assert.equal(speechVoice('سلام'), 'ur-PK-UzmaNeural');
  assert.equal(speechVoice('नमस्ते'), 'hi-IN-SwaraNeural'); assert.equal(speechVoice('Hello', 'en', 'custom'), 'custom');
});

test('real FFmpeg produces OGG Opus from a synthetic WAV', async () => {
  const samples = 16000;
  const wav = Buffer.alloc(44 + samples * 2);
  wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8); wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22); wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28);
  wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) wav.writeInt16LE(Math.round(Math.sin(i * 2 * Math.PI * 440 / 16000) * 4000), 44 + i * 2);
  const audio = await convertToOpus(wav); assert.equal(audio.subarray(0, 4).toString(), 'OggS'); assert.ok(audio.includes(Buffer.from('OpusHead')));
});

test('conversion failures are bounded and returned to the text fallback', async () => {
  await assert.rejects(convertToOpus(Buffer.from('not audio')), /conversion failed/);
  await assert.rejects(convertToOpus(Buffer.from(''), { executable: 'nonexistent-bizxus-ffmpeg' }), /unavailable/);
});

test('a stuck download cannot hold the chat queue forever', async () => {
  const message = { key: {}, message: { audioMessage: {} } };
  await assert.rejects(downloadVoiceBuffer({}, message, {}, { timeoutMs: 15, download: () => new Promise(() => {}) }), /timed out/);
});

test('speech worker deadlines terminate resources rather than hanging the bridge', async () => {
  await assert.rejects(synthesizeEdge('Synthetic deadline test', { timeoutMs: 1 }), /timed out/);
});
