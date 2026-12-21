import { useEffect, useRef, useState } from 'react';
import { recordAudio, RECORDING_SECONDS } from './recording';
import { authHeaders } from './api';

export default function Dictation({ available, reason, disabled, onTranscript, onBusy, onBegin }: {
  available: boolean; reason?: string | null; disabled: boolean;
  onTranscript: (text: string) => void; onBusy: (busy: boolean) => void; onBegin: () => void;
}) {
  const [phase, setPhase] = useState<'idle' | 'permission' | 'recording' | 'transcribing'>('idle');
  const [notice, setNotice] = useState<{ text: string; error?: boolean }>();
  const [seconds, setSeconds] = useState(0);
  const session = useRef<ReturnType<typeof recordAudio> | undefined>(undefined);
  const upload = useRef<AbortController | undefined>(undefined);
  const generation = useRef(0);
  const deliver = useRef(onTranscript);
  const busy = phase !== 'idle';
  useEffect(() => { onBusy(busy); }, [busy, onBusy]);
  useEffect(() => { deliver.current = onTranscript; }, [onTranscript]);
  useEffect(() => {
    function release() { generation.current++; session.current?.cancel(); upload.current?.abort(); }
    function hide() { release(); setPhase('idle'); setNotice(undefined); onBusy(false); }
    window.addEventListener('pagehide', hide);
    return () => { release(); onBusy(false); window.removeEventListener('pagehide', hide); };
  }, [onBusy]);
  useEffect(() => {
    if (phase !== 'recording') return;
    const start = Date.now();
    const timer = setInterval(() => setSeconds(Math.min(RECORDING_SECONDS, Math.floor((Date.now() - start) / 1000))), 250);
    return () => clearInterval(timer);
  }, [phase]);
  function cancel() {
    generation.current++; session.current?.cancel(); upload.current?.abort();
    setPhase('idle'); setNotice(undefined);
  }
  function start() {
    if (busy || disabled) return;
    if (!available) { setNotice({ text: reason ?? 'Local dictation is not installed. Text chat is available.', error: true }); return; }
    onBegin(); onBusy(true); setNotice(undefined); setSeconds(0); setPhase('permission');
    const version = ++generation.current;
    session.current = recordAudio({
      onStart: () => { if (generation.current === version) setPhase('recording'); },
      onStop: () => { if (generation.current === version) setPhase('transcribing'); },
      onError: text => { if (generation.current === version) { setPhase('idle'); setNotice({ text, error: true }); } },
      onAudio: audio => {
        if (generation.current !== version) return;
        const controller = new AbortController(); upload.current = controller;
        void (async () => {
          try {
            const response = await fetch('/speech/transcriptions', {
              method: 'POST', headers: { 'Content-Type': 'audio/wav', ...authHeaders() }, body: audio, signal: controller.signal,
            });
            const value = await response.json();
            if (generation.current !== version) return;
            if (!response.ok) throw new Error(value?.error?.message ?? 'Local dictation failed. Try recording again.');
            deliver.current(value.text);
            setNotice({ text: 'Transcription added. Edit your message before sending.' });
          } catch (error) {
            if (generation.current === version) setNotice({ text: error instanceof Error ? error.message : 'Local dictation failed. Try again.', error: true });
          } finally { if (generation.current === version) setPhase('idle'); }
        })();
      },
    });
  }
  return <>
    <button type="button" className={`mic-button ${phase === 'recording' ? 'recording' : ''}`}
      disabled={disabled || busy} aria-label="Record a message" title="Record a message locally" onClick={start}>
      <svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
        <rect x="9" y="3" width="6" height="12" rx="3" /><path d="M6 11v1a6 6 0 0 0 12 0v-1M12 18v3m-3 0h6" />
      </svg>
    </button>
    {(busy || notice) && <div className={`dictation-notice ${notice?.error ? 'dictation-error' : ''}`} role={notice?.error ? 'alert' : 'status'}>
      <span>{phase === 'permission' ? 'Allow microphone access in your browser.' : phase === 'recording' ?
        `Recording · ${seconds}s / ${RECORDING_SECONDS}s` : phase === 'transcribing' ? 'Transcribing on this device…' : notice?.text}</span>
      {phase === 'recording' && <button type="button" className="quiet" onClick={() => session.current?.stop()}>Stop recording</button>}
      <button type="button" className="quiet" onClick={cancel}>{busy ? 'Cancel recording' : 'Dismiss'}</button>
    </div>}
  </>;
}
