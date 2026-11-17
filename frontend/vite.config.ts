import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue()], base: '/static/',
  build: {outDir: '../backend/src/finance_manager/static', emptyOutDir: true},
  server: {port: 5173, strictPort: true, proxy: {
    '/api': {target: 'http://127.0.0.1:8000', changeOrigin: false},
    '/health': {target: 'http://127.0.0.1:8000', changeOrigin: false},
  }},
  test: {environment: 'jsdom', include: ['tests/**/*.test.ts'], globals: true},
})
