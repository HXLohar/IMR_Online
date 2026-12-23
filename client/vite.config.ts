import { readFileSync } from 'node:fs'
import { SORT_KEY } from './src/tiles'
import { defineConfig } from 'vite'

export default defineConfig({
  define: {
    __TILE_IMAGES__: JSON.stringify(Object.fromEntries(
      [...Object.keys(SORT_KEY), 'tile_back'].map(name => {
        const png = readFileSync(new URL(`../images/tiles/${name}.png`, import.meta.url))
        return [name, `data:image/png;base64,${png.toString('base64')}`]
      }),
    )),
  },
  publicDir: '../images',
  build: { rollupOptions: { input: ['index.html', 'fairness.html', 'board-editor.html'] } },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
      },
      '/ws': {
        target: 'ws://localhost:8000',
        ws: true,
      },
    },
  },
})
