import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The frontend lives in the repo root, so root/src is the app and the backend is
// a sibling subproject reached through this proxy in development.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.DEVSCOPE_BACKEND || 'http://localhost:4000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: true,
  },
});
