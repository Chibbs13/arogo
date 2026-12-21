import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: { outDir: '../src/arogo/web', emptyOutDir: true },
  server: {
    strictPort: true,
    proxy: Object.fromEntries(
      ['/agents', '/agent-proposals', '/runs', '/health', '/speech'].map(path =>
        [path, { target: 'http://127.0.0.1:8000', changeOrigin: false }]),
    ),
  },
});
