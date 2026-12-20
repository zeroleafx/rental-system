import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    host: '0.0.0.0',
    port: 5173,
    headers: {
      'X-Content-Type-Options': 'nosniff',
      'X-Frame-Options': 'DENY',
      'Content-Security-Policy': "script-src 'self'; script-src-attr 'none'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
      'Referrer-Policy': 'no-referrer',
    },
    strictPort: true,
    watch: { usePolling: true },
    proxy: {
      '/api': {
        target: 'http://backend:8000',
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (outgoing, incoming) => {
            outgoing.removeHeader('X-Rental-Client-IP');
            const address = incoming.socket.remoteAddress;
            if (address) outgoing.setHeader('X-Rental-Client-IP', address);
          });
        },
      },
    },
  },
});
