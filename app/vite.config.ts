/// <reference types="vitest/config" />
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import {defineConfig, type PluginOption} from 'vite';

const root = fileURLToPath(new URL('.', import.meta.url));

function copyDemoFavicons(outDir: string): PluginOption {
  return {
    name: 'copy-demo-favicons',
    closeBundle() {
      const webDir = path.resolve(root, '../web');
      for (const name of ['favicon.svg', 'favicon.ico', 'apple-touch-icon.png']) {
        const src = path.join(webDir, name);
        if (fs.existsSync(src)) fs.copyFileSync(src, path.join(outDir, name));
      }
    },
  };
}

// Built pages are served by backend/server.py: /_vsl/login and /_vsl/dashboard read
// web/app/{login,dashboard}.html and fill {{CSRF}}; hashed files live in /_vsl/app/assets/.
// In --mode demo, builds a static GitHub Pages bundle in app/dist-demo/ using index.html.
export default defineConfig(({mode}) => {
  const isDemo = mode === 'demo';
  const outDir = fileURLToPath(new URL(isDemo ? './dist-demo' : '../web/app', import.meta.url));
  const input: Record<string, string> = isDemo
    ? {index: root + 'index.html'}
    : {login: root + 'login.html', dashboard: root + 'dashboard.html'};
  const plugins: PluginOption[] = isDemo
    ? [react(), tailwindcss(), copyDemoFavicons(outDir)]
    : [react(), tailwindcss()];
  return {
    base: isDemo ? './' : '/_vsl/app/',
    define: {
      'import.meta.env.VITE_DEMO_MODE': JSON.stringify(isDemo ? '1' : '0'),
    },
    plugins,
    build: {
      outDir,
      emptyOutDir: true,
      assetsInlineLimit: 0,
      modulePreload: {polyfill: false},
      rollupOptions: {input},
    },
    test: {environment: 'jsdom', include: ['tests/**/*.test.{ts,tsx}']},
  };
});
