import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Local dev proxies to the API on localhost. In Docker the frontend is served as
// static files behind Nginx, so this proxy is only used by `npm run dev`.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://localhost:8000',
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    rollupOptions: {
      output: {
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          charts: ['recharts'],
          state: ['zustand', 'react-query'],
        },
      },
    },
  },
});