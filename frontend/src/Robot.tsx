import type { CSSProperties } from 'react';

// Avatar recipe v1: immutable agent ID -> palette and geometry. No inference, assets or saved UI state.
const colors = [
  ['#dfb294', '#b47d5d'], ['#a9c9ad', '#658a72'], ['#bcb5db', '#8575a8'],
  ['#a8c6d8', '#618aa2'], ['#ddc58c', '#a78c4e'], ['#d8aebc', '#a17388'],
];
export function appearance(id: string) {
  let hash = 0;
  for (const char of id) hash = (Math.imul(hash, 31) + char.codePointAt(0)!) >>> 0;
  return { color: id === 'arogo' ? 0 : hash % colors.length, shape: id === 'arogo' ? 0 : (hash >>> 4) % 3,
    antenna: id === 'arogo' ? 0 : (hash >>> 8) % 3, eyes: id === 'arogo' ? 0 : (hash >>> 12) % 2 };
}
export type RobotState = 'idle' | 'working' | 'error';
export default function Robot({ id, state = 'idle', size = 48 }: {
  id: string; state?: RobotState; size?: number;
}) {
  const look = appearance(id);
  const [light, dark] = colors[look.color];
  const style = { '--shell-light': light, '--shell-dark': dark } as CSSProperties;
  return <svg className={`robot robot--${state}`} width={size} height={size} viewBox="0 0 64 64"
    aria-hidden="true" focusable="false" style={style}
    data-appearance={`v1:${look.color}:${look.shape}:${look.antenna}:${look.eyes}`}>
    <g className="robot-head">
      <g className="robot-antenna" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
        {look.antenna === 0 ? <path d="M32 18v-7" /> : look.antenna === 1 ?
          <path d="M37 18l6-8" /> : <path d="M27 18l-6-6h-5" />}
        <circle className="robot-light" cx={look.antenna === 0 ? 32 : look.antenna === 1 ? 44 : 14}
          cy={look.antenna === 0 ? 8 : look.antenna === 1 ? 8 : 12} r="3" stroke="none" />
      </g>
      <path d={look.shape === 1 ? 'M11 32H6v10h5m42-10h5v10h-5' : look.shape === 2 ?
        'M11 31l-6 6 6 6m42-12 6 6-6 6' : 'M10 31H7v13h4m42-13h4v13h-4'}
        fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
      {look.shape === 0 ? <rect className="robot-shell" x="11" y="18" width="42" height="34" rx="11" /> :
        look.shape === 1 ? <path className="robot-shell" d="M11 37c0-13 8-22 21-22s21 9 21 22v6c0 7-5 11-12 11H23c-7 0-12-4-12-11z" /> :
          <path className="robot-shell" d="M18 19h28l9 18-6 16H15L9 37z" />}
      <rect x="17" y="27" width="30" height="18" rx="7" className="robot-face" />
      <g className="robot-eyes" fill="currentColor">
        {look.eyes === 0 ? <><rect x="23" y="32" width="4" height="6" rx="2" /><rect x="37" y="32" width="4" height="6" rx="2" /></> :
          <><circle cx="25" cy="35" r="2.5" /><circle cx="39" cy="35" r="2.5" /></>}
      </g>
      {look.eyes === 1 && <path d="M22 30l5-1m10 0 5 1" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />}
      <path className="robot-mouth" d={state === 'error' ? 'M29 41q3-3 6 0' : state === 'working' ?
        'M30 40h4' : look.shape === 2 ? 'M28 40q4 4 8-1' : 'M29 40q3 2 6 0'} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M24 55h16" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" opacity=".35" />
    </g>
  </svg>;
}
