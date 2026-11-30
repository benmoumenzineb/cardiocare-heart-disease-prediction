import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    host: 'localhost',
    port: 5174,
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.CARDIOCARE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true
      }
    }
  }
});
