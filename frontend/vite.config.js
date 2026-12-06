import { defineConfig } from 'vite';
export default defineConfig({
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    watch: { usePolling: true },
    proxy: {
      '/api': { target: 'http://backend:8000', changeOrigin: true },
      ...(process.env.RENTAL_ACCOUNT_PROXY === '1'
        ? { '^/account/': { target: 'http://account:8000', changeOrigin: false } }
        : {}),
    },
  },
});
