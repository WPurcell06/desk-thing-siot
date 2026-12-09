/// <reference types="vite/client" />

// Build-time settings for the GSD to-do pages (see src/gsd.ts). Put them in .env.local (git-ignored), never in a committed file.
interface ImportMetaEnv {
  readonly VITE_GSD_ENABLED?: string;   // "1" adds the To-dos and Now pages; anything else leaves the kiosk exactly as before
  readonly VITE_GSD_URL?: string;       // API base, for example http://nas.local:8787
  readonly VITE_GSD_TOKEN?: string;     // a hub scope token: gsd-token create --name desk-hub --scope hub
}
interface ImportMeta { readonly env: ImportMetaEnv }
