import { defineConfig } from 'vite';
import { readdirSync, unlinkSync, readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

// Keep all URLs relative to Home Assistant's per-session ingress prefix.
export default defineConfig(({ mode }) => {
  const charts = mode === 'charts';
  return {
    base: './',
    publicDir: false,
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    esbuild: { legalComments: 'eof' },
    plugins: charts
      ? []
      : [
          {
            name: 'solar-panel',
            transformIndexHtml() {
              const id = createHash('sha256')
                .update(readFileSync('../app/vendor/echarts.min.js'))
                .digest('hex')
                .slice(0, 12);
              return [
                {
                  tag: 'script',
                  attrs: { defer: true, src: './vendor/echarts.min.js?v=' + id },
                  injectTo: 'head-prepend',
                },
              ];
            },
            writeBundle(_, bundle) {
              // This directory contains only generated assets. Never empty app/ (Python sources).
              for (const file of readdirSync('../app/assets')) {
                if (/^[\w-]+-[\w-]{8}\.(css|js)$/.test(file) && !bundle['assets/' + file])
                  unlinkSync('../app/assets/' + file);
              }
            },
          },
        ],
    build: {
      outDir: charts ? '../app/vendor' : '../app',
      emptyOutDir: false,
      target: 'es2020',
      cssMinify: true,
      modulePreload: { polyfill: false },
      ...(charts
        ? {
            lib: {
              entry: 'src/charts-vendor.ts',
              name: 'echarts',
              formats: ['umd' as const],
              fileName: () => 'echarts.min.js',
            },
          }
        : { rollupOptions: { input: 'panel.html' } }),
    },
  };
});
