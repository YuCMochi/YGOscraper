import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
  ],
  // 產生 dist/.vite/license.md，安裝檔要附上前端套件的授權
  build: { license: true },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
