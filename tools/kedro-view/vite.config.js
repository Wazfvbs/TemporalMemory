import { defineConfig } from 'vite';
export default defineConfig({base: '/diagnostics/kedro/', server: {proxy: {'/api/rebuild': 'http://127.0.0.1:8010'}}});
