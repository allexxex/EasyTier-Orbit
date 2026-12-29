import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { viteSingleFile } from 'vite-plugin-singlefile'
export default defineConfig(({ mode }) => {
  const demo = mode === 'showcase'
  return {
    base: './',
    plugins: [vue(), ...(demo ? [viteSingleFile()] : [])],
    build: { outDir: demo ? 'preview' : 'dist', emptyOutDir: true },
  }
})
