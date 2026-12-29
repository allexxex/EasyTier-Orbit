import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { viteSingleFile } from 'vite-plugin-singlefile'

export default defineConfig(({ mode }) => {
  const demo = mode === 'showcase'
  return {
    plugins: [vue(), ...(demo ? [viteSingleFile()] : [])],
    server: { proxy: { '/api': 'http://127.0.0.1:17980' } },
    build: { outDir: demo ? 'preview' : '../backend/internal/webui/dist', emptyOutDir: true },
  }
})
