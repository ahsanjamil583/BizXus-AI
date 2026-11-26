// Explicit provider test: synthetic phrases only, never a WhatsApp message/contact.
import { mkdtemp, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { synthesizeVoice } from '../src/voice-audio.js';

const directory = await mkdtemp(path.join(os.tmpdir(), 'bizxus-voice-smoke-'));
for (const [language, text] of [
  ['english', 'Hello. What are your opening hours?'],
  ['urdu', 'السلام علیکم، آپ کے کاروبار کے اوقات کیا ہیں؟'],
]) {
  const audio = await synthesizeVoice(text, { timeoutMs: 15000 });
  if (audio.subarray(0, 4).toString() !== 'OggS' || !audio.includes(Buffer.from('OpusHead'))) throw new Error('Invalid voice-note format');
  await writeFile(path.join(directory, `${language}.ogg`), audio);
  console.log(JSON.stringify({ language, passed: true, bytes: audio.length, directory }));
}
