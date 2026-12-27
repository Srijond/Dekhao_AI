import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Served from https://srijond.github.io/Dekhao_AI/
export default defineConfig({
  base: '/Dekhao_AI/',
  plugins: [react()],
})
