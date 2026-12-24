import { useEffect, useRef, useState } from 'react';
import App from './App';
import { errorText, request, setCsrf } from './api';

type Session = { authenticated: boolean; csrf: string | null };

export default function OperatorSession() {
  const [session, setSession] = useState<Session | null>(null);
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const lock = useRef(false);
  useEffect(() => {
    function locked() { setCsrf(null); setSession({ authenticated: false, csrf: null }); }
    window.addEventListener('arogo-locked', locked);
    void request<Session>('/session').then(value => { setCsrf(value.csrf); setSession(value); })
      .catch(error => setError(errorText(error)));
    return () => window.removeEventListener('arogo-locked', locked);
  }, []);
  async function unlock() {
    if (lock.current) return;
    lock.current = true; setPending(true); setError('');
    try {
      await request<Session>('/session', { token });
      // Every restart locks the app, so this tab may still hold the version from before an update.
      location.reload();
    } catch (error) { setError(errorText(error)); lock.current = false; setPending(false); }
  }
  if (session?.authenticated) return <App />;
  return <main className="operator-login"><h1>arogo</h1><p>Unlock your local workspace.</p>
    <form onSubmit={event => { event.preventDefault(); void unlock(); }}>
      <label htmlFor="operator-code">Operator code</label>
      <input id="operator-code" type="password" autoComplete="off" value={token} onChange={event => setToken(event.target.value)} disabled={pending} />
      <p>Use the code shown in the console where you started Arogo.</p>
      <button type="submit" disabled={pending || !session || token.length < 32}>{pending ? 'Unlocking…' : 'Unlock Arogo'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </main>;
}
