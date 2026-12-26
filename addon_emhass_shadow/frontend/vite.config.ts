import { defineConfig } from 'vite';

// Both entry points run from the add-on under an arbitrary HA ingress prefix.
export default defineConfig(({ mode }) => {
  const charts = mode === 'charts';
  return {
    base: './',
    publicDir: false,
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    esbuild: { legalComments: 'eof' },
    build: {
      outDir: charts ? '../app/vendor' : '../app',
      emptyOutDir: false,
      target: 'es2020',
      cssMinify: true,
      lib: {
        entry: charts ? 'src/charts-vendor.ts' : 'src/main.tsx',
        name: charts ? 'echarts' : 'SolarReserve',
        formats: charts ? ['umd'] : ['iife'],
        fileName: () => (charts ? 'echarts.min.js' : 'panel.js'),
        cssFileName: 'panel',
      },
    },
  };
});
