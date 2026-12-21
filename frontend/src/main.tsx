import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import OperatorSession from './OperatorSession';
import './style.css';

createRoot(document.getElementById('root')!).render(<StrictMode><OperatorSession /></StrictMode>);
