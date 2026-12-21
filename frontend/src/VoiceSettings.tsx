import type useVoice from './useVoice';

export default function VoiceSettings({ voice, name }: { voice: ReturnType<typeof useVoice>; name: string }) {
  const unavailable = voice.preference?.voice_uri && !voice.voices.some(v => v.voiceURI === voice.preference?.voice_uri);
  return <section className="voice-settings" aria-label={`Voice for ${name}`}>
    <label htmlFor="agent-voice">Voice</label>
    <select id="agent-voice" value={voice.preference?.voice_uri ?? ''} disabled={voice.saving || !voice.settings}
      onChange={event => { void voice.save({ voice_uri: event.target.value || null,
        auto_read: event.target.value ? voice.preference?.auto_read ?? false : false }); }}>
      <option value="">{voice.voices.length ? 'No voice' : 'No local voices available'}</option>
      {unavailable && <option value={voice.preference!.voice_uri!}>Saved voice is unavailable</option>}
      {voice.voices.map(item => <option value={item.voiceURI} key={item.voiceURI}>{item.name} · {item.lang}</option>)}
    </select>
    <div className="voice-options"><button className="quiet" disabled={voice.saving || !voice.preference?.voice_uri || Boolean(unavailable)}
      onClick={() => voice.speaking === 'preview' ? voice.stop() : voice.speak(`Hello, I'm ${name}.`, 'preview')}>
      {voice.speaking === 'preview' ? 'Stop preview' : 'Preview voice'}</button>
      <label><input type="checkbox" checked={voice.preference?.auto_read ?? false} disabled={voice.saving || !voice.preference?.voice_uri || Boolean(unavailable)}
        onChange={event => { void voice.save({ voice_uri: voice.preference?.voice_uri ?? null, auto_read: event.target.checked }); }} />Read new replies</label></div>
    {!voice.voices.length && <p>Install device voices to read replies locally. Text chat is always available.</p>}
  </section>;
}
