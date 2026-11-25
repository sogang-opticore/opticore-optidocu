/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The dev server forwards API calls to the backend, so the page and the API share one origin.
// Point OPTIDOCU_API at another backend (for example an SSH tunnel to the team server) when needed.
const api = process.env.OPTIDOCU_API ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: api, changeOrigin: true },
      '/health': { target: api, changeOrigin: true },
    },
  },
  test: {
    environment: 'node',
  },
})
