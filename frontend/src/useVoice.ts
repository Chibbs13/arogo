import { useCallback, useEffect, useRef, useState } from 'react';
import { errorText, request } from './api';
import type { SpeechSettings, VoicePreference } from './api';

export function localVoices(): SpeechSynthesisVoice[] {
  return window.speechSynthesis?.getVoices().filter(voice => voice.localService === true)
    .sort((a, b) => a.voiceURI.localeCompare(b.voiceURI)) ?? [];
}

export default function useVoice(agentId: string) {
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [settings, setSettings] = useState<SpeechSettings>();
  const [error, setError] = useState<string>();
  const [savingId, setSavingId] = useState<string>();
  const [speaking, setSpeaking] = useState<string>();
  const preferences = useRef<Record<string, VoicePreference>>({});
  const active = useRef(agentId);
  const utterance = useRef<SpeechSynthesisUtterance | undefined>(undefined);
  const timeout = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const locks = useRef(new Set<string>());
  const reserved = useRef(new Map<string, string | null>());
  const revisions = useRef<Record<string, number>>({});
  const stop = useCallback(() => {
    utterance.current = undefined; clearTimeout(timeout.current);
    window.speechSynthesis?.cancel(); setSpeaking(undefined);
  }, []);
  useEffect(() => {
    function update() { setVoices(localVoices()); }
    update(); window.speechSynthesis?.addEventListener('voiceschanged', update);
    window.addEventListener('pagehide', stop);
    return () => {
      window.speechSynthesis?.removeEventListener('voiceschanged', update);
      window.removeEventListener('pagehide', stop); stop();
    };
  }, [stop]);
  useEffect(() => {
    active.current = agentId;
    let cancelled = false;
    const before = { ...revisions.current };
    const inFlight = new Set(locks.current);
    void request<SpeechSettings>('/speech').then(value => {
      if (cancelled) return;
      const merged = { ...value.preferences };
      // A GET begun before a local save must not replace that save's result.
      for (const [id, revision] of Object.entries(revisions.current)) {
        if ((inFlight.has(id) || revision !== before[id]) && preferences.current[id]) merged[id] = preferences.current[id];
      }
      preferences.current = merged; setSettings({ ...value, preferences: merged }); setError(undefined);
    }).catch(error => { if (!cancelled) setError(errorText(error)); });
    return () => { cancelled = true; stop(); };
  }, [agentId, stop]);
  const save = useCallback(async (id: string, value: VoicePreference) => {
    if (locks.current.has(id)) return;
    locks.current.add(id);
    revisions.current[id] = (revisions.current[id] ?? 0) + 1;
    reserved.current.set(id, value.voice_uri);
    if (active.current === id) { setSavingId(id); setError(undefined); stop(); }
    try {
      const saved = await request<VoicePreference>(`/agents/${encodeURIComponent(id)}/voice`, value);
      preferences.current = { ...preferences.current, [id]: saved };
      setSettings(old => old ? { ...old, preferences: preferences.current } : old);
    } catch (error) { if (active.current === id) setError(errorText(error)); }
    finally {
      locks.current.delete(id); reserved.current.delete(id);
      setSavingId(current => current === id ? undefined : current);
    }
  }, [stop]);
  const preference = settings?.preferences[agentId];
  useEffect(() => {
    if (!settings || preference || preferences.current[agentId] || !voices.length || locks.current.has(agentId)) return;
    const used = new Set([...Object.values(preferences.current).map(p => p.voice_uri), ...reserved.current.values()]);
    const selected = voices.find(voice => !used.has(voice.voiceURI)) ?? voices[0];
    void save(agentId, { voice_uri: selected.voiceURI, auto_read: false });
  }, [settings, preference, voices, agentId, save]);

  const speak = useCallback((text: string, key: string) => {
    stop();
    const voice = localVoices().find(v => v.voiceURI === preferences.current[active.current]?.voice_uri);
    if (!voice) { setError('Choose an available local voice in About before reading aloud.'); return; }
    // Avoid reading Markdown destinations/formatting as speech. This never changes stored text.
    const plain = text.replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/[`*#_~]/g, '').trim();
    if (!plain) return;
    if (plain.length > 6000) { setError('This reply is too long to read aloud. The limit is 6,000 characters.'); return; }
    const item = new SpeechSynthesisUtterance(plain); item.voice = voice; item.lang = voice.lang;
    item.onend = () => { if (utterance.current === item) { clearTimeout(timeout.current); utterance.current = undefined; setSpeaking(undefined); } };
    item.onerror = event => {
      if (utterance.current !== item) return;
      stop(); setError(`Local voice playback failed (${event.error}). You can still read the reply.`);
    };
    utterance.current = item; setError(undefined); setSpeaking(key);
    timeout.current = setTimeout(() => { if (utterance.current === item) { stop(); setError('Reading stopped at the two-minute limit.'); } }, 120000);
    try { window.speechSynthesis.speak(item); }
    catch { stop(); setError('Local voice playback is unavailable. You can still read the reply.'); }
  }, [stop]);
  const readNew = useCallback((id: string, text: string) => {
    // Called only for this browser's newly completed send; never when loading history.
    if (active.current === id && preferences.current[id]?.auto_read && preferences.current[id]?.voice_uri)
      speak(text, 'new-reply');
  }, [speak]);
  return { voices, preference, settings, error, saving: savingId === agentId, speaking, stop, speak, readNew,
    save: (value: VoicePreference) => save(agentId, value) };
}
