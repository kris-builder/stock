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
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes('node_modules')) return;
            if (id.includes('lightweight-charts')) return 'vendor-charts';
            if (
              id.includes('react-markdown') ||
              id.includes('remark-') ||
              id.includes('rehype-') ||
              id.includes('unified') ||
              id.includes('micromark') ||
              id.includes('mdast-') ||
              id.includes('hast-') ||
              id.includes('unist-') ||
              id.includes('vfile')
            ) {
              return 'vendor-markdown';
            }
            if (id.includes('react-dom') || id.includes('node_modules/react/') || id.includes('node_modules\\react\\') || id.includes('scheduler')) {
              return 'vendor-react';
            }
          },
        },
      },
    },
  };
});
