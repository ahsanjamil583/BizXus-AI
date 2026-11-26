// Archive's receive -> Whisper -> reply -> OGG/PTT flow, adapted to the BizXus API.
import { downloadVoiceBuffer, extractAudioMessage, speechChunks, speechVoice, synthesizeVoice } from './voice-audio.js';

export async function transcribeViaBackend({ apiBaseUrl, tenantId, bridgeToken, audio, fetchImpl = fetch }) {
  const body = new FormData();
  body.set('tenantId', tenantId);
  body.set('file', new Blob([audio], { type: 'audio/ogg' }), 'voice.ogg');
  const response = await fetchImpl(`${apiBaseUrl}/whatsapp/bridge/transcribe`, {
    method: 'POST', headers: { 'X-BizXus-Bridge-Token': bridgeToken }, body, signal: AbortSignal.timeout(55000),
  });
  if (!response.ok) {
    const error = new Error('Voice transcription unavailable'); error.status = response.status; throw error;
  }
  const result = (await response.json())?.data;
  if (!result?.text?.trim()) throw new Error('Empty voice transcript');
  return result;
}

export async function handleVoiceNote({ socket, message, logger, transcribe, requestReply,
  customerPhone, customerName, rawPayload, download = downloadVoiceBuffer, synthesize = synthesizeVoice,
  replyMode = process.env.VOICE_REPLY_MODE || 'auto', ttsVoice = process.env.TTS_VOICE || '',
  alsoSendText = process.env.VOICE_REPLY_ALSO_SEND_TEXT === 'true', isCurrent = () => true,
  onStage = () => {} }) {
  const chatId = message.key.remoteJid;
  const send = async (content) => { if (isCurrent()) await socket.sendMessage(chatId, content, { quoted: message }); };
  const presence = async (state) => { try { if (isCurrent()) await socket.sendPresenceUpdate(state, chatId); } catch { /* Reconnecting. */ } };
  if (!extractAudioMessage(message.message)) return false;
  try {
    await presence('recording');
    let transcript;
    let stage = 'download';
    try {
      onStage(stage);
      const audio = await download(socket, message, logger);
      stage = 'transcription'; onStage(stage);
      transcript = await transcribe(audio);
    }
    catch (error) {
      onStage(`${stage}-failed`, Number.isInteger(error.status) ? error.status : undefined);
      // Revoked tenant tokens / disabled auto-replies must not send an unsolicited fallback.
      if (![401, 403].includes(error.status)) await send({ text: 'I could not understand this voice note. Please send a clear voice note of two minutes or less, or type your message.' });
      return true;
    }
    if (!isCurrent()) return true;
    let result;
    try {
      onStage('business-reply');
      result = await requestReply({ customerPhone, customerName, messageText: transcript.text,
        providerMessageId: message.key.id, voiceLanguage: replyMode === 'never' ? '' : transcript.language || 'auto',
        rawPayload: { ...rawPayload, inputType: 'voice', voiceLanguage: transcript.language || '' } });
    } catch (error) {
      onStage('business-reply-failed', Number.isInteger(error.status) ? error.status : undefined);
      if (![401, 403].includes(error.status)) await send({ text: 'Sorry, the business assistant could not respond right now. Please try again shortly.' });
      return true;
    }
    if (!result?.reply || !isCurrent()) { onStage('no-reply-or-stale-session'); return true; } // Existing gates.
    if (replyMode === 'never') { await send({ text: result.reply }); return true; }
    const speech = result.speechText || result.reply;
    const parts = speechChunks(speech);
    const audio = [];
    try {
      onStage('speech-generation');
      // Synthesize all parts before delivery so a later TTS failure falls back once
      // without repeating a half-spoken response or clipping long prices/catalogs.
      for (const part of parts) audio.push(await synthesize(part, { voice: speechVoice(part, transcript.language, ttsVoice) }));
      if (!audio.length) throw new Error('Empty spoken reply');
    } catch {
      onStage('speech-failed-text-fallback');
      await send({ text: result.reply }); return true;
    }
    // A send failure may mean WhatsApp already accepted the PTT. Do not replay it
    // or rerun the business agent (which may have created an order).
    onStage('sending-voice');
    for (const buffer of audio) await send({ audio: buffer, mimetype: 'audio/ogg; codecs=opus', ptt: true });
    onStage('voice-sent');
    // Checkout links must remain tappable even when voice-only replies are preferred.
    if (alsoSendText || /https?:\/\/\S+/i.test(result.reply)) await send({ text: result.reply });
    return true;
  } finally { await presence('paused'); }
}
