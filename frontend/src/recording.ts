// Audio stays in memory. Only a bounded mono PCM WAV goes to the loopback backend.
export const RECORDING_SECONDS = 60;
const MAX_BYTES = 2 * 1024 * 1024;

export function pcmWav(samples: Float32Array): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const word = (offset: number, text: string) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  word(0, 'RIFF'); view.setUint32(4, buffer.byteLength - 8, true); word(8, 'WAVE');
  word(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, 16000, true); view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); word(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((sample, i) => {
    const value = Math.max(-1, Math.min(1, sample));
    view.setInt16(44 + i * 2, value * (value < 0 ? 32768 : 32767), true);
  });
  return new Blob([buffer], { type: 'audio/wav' });
}

async function wavFromRecording(blob: Blob): Promise<Blob> {
  const context = new AudioContext();
  try {
    const decoded = await context.decodeAudioData(await blob.arrayBuffer());
    if (decoded.duration > RECORDING_SECONDS + 1) throw new Error('The recording is too long. Record up to 60 seconds.');
    const frames = Math.min(Math.ceil(decoded.duration * 16000), RECORDING_SECONDS * 16000);
    if (!frames) throw new Error('The recording was empty. Try again.');
    const offline = new OfflineAudioContext(1, frames, 16000);
    const source = offline.createBufferSource(); source.buffer = decoded;
    source.connect(offline.destination); source.start();
    const audio = await offline.startRendering();
    return pcmWav(audio.getChannelData(0));
  } finally { await context.close(); }
}

export function microphoneError(error: unknown): string {
  if (error instanceof DOMException) {
    if (['NotAllowedError', 'SecurityError'].includes(error.name)) return 'Microphone permission was denied. Allow it in your browser settings to record.';
    if (error.name === 'NotFoundError') return 'No microphone is available. Connect a microphone or type your message.';
    if (['NotReadableError', 'AbortError'].includes(error.name)) return 'The microphone could not be opened. Check that another app is not using it.';
  }
  return error instanceof Error ? error.message : 'Recording failed. You can still type your message.';
}

export function recordAudio(events: {
  onStart: () => void; onStop: () => void;
  onAudio: (audio: Blob) => void; onError: (message: string) => void;
}) {
  let stream: MediaStream | undefined;
  let recorder: MediaRecorder | undefined;
  let chunks: Blob[] = [];
  let size = 0;
  let cancelled = false;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  function release() {
    clearTimeout(timer);
    const captured = stream; stream = undefined;
    captured?.getTracks().forEach(track => { track.onended = null; track.stop(); });
  }
  function stop() {
    if (stopped) return;
    stopped = true; release();
    if (recorder?.state === 'recording') recorder.stop();
  }
  function cancel() { cancelled = true; stop(); chunks = []; }
  function fail(error: unknown) {
    if (cancelled) return;
    cancel(); events.onError(microphoneError(error));
  }
  void (async () => {
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined')
        throw new Error('Recording is unavailable in this browser. You can still type your message.');
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true }, video: false });
      if (cancelled) { release(); return; }
      recorder = new MediaRecorder(stream, { audioBitsPerSecond: 64000 });
      recorder.ondataavailable = event => {
        if (cancelled) return;
        size += event.data.size;
        if (size > MAX_BYTES) { fail(new Error('Recording exceeds the 2 MiB limit. Record a shorter message.')); return; }
        chunks.push(event.data);
      };
      recorder.onerror = () => fail(new Error('Recording failed. Check your microphone and try again.'));
      recorder.onstop = () => {
        release();
        const type = recorder?.mimeType;
        if (recorder) { recorder.ondataavailable = null; recorder.onerror = null; recorder.onstop = null; }
        recorder = undefined;
        if (cancelled) return;
        events.onStop();
        const blob = new Blob(chunks, { type }); chunks = [];
        void wavFromRecording(blob).then(audio => { if (!cancelled) events.onAudio(audio); }).catch(fail);
      };
      stream.getAudioTracks().forEach(track => { track.onended = () => fail(new Error('The microphone disconnected. Record again or type your message.')); });
      recorder.start(250); events.onStart();
      timer = setTimeout(stop, RECORDING_SECONDS * 1000);
    } catch (error) { fail(error); }
  })();
  return { stop, cancel };
}
