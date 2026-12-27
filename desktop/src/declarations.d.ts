/// <reference types="@electron-forge/plugin-vite/forge-vite-env" />

interface Window {
  dekhao: import('./shared/ipc').DekhaoApi;
}

declare module '*.css';
declare module '*.svg' {
  const url: string;
  export default url;
}
