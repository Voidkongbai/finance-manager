import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import { copyFileSync, mkdirSync } from 'node:fs'
export default defineConfig({
  plugins: [
    vue(),
    {
      name: 'local-api-docs',
      closeBundle() {
        const target = new URL('../backend/src/finance_manager/static/apidocs/', import.meta.url)
        mkdirSync(target, { recursive: true })
        for (const name of ['swagger-ui-bundle.js', 'swagger-ui.css', 'LICENSE'])
          copyFileSync(
            new URL('./node_modules/swagger-ui-dist/' + name, import.meta.url),
            new URL(name, target),
          )
      },
    },
  ],
  base: '/static/',
  build: { outDir: '../backend/src/finance_manager/static', emptyOutDir: true },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false },
      '/health': { target: 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
  test: { environment: 'jsdom', include: ['tests/**/*.test.ts'], globals: true },
})
