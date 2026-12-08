import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd());
  const proxy = {
    '/api': {
      target: process.env.VITE_API_BASE || env.VITE_API_BASE || 'http://127.0.0.1:8000',
      changeOrigin: true,
    },
  };
  return {
    plugins: [react(), tailwindcss()],
    server: { port: 15173, strictPort: true, proxy },
    preview: { port: 15173, strictPort: true, proxy },
  };
});
