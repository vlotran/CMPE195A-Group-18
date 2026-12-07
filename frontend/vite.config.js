import process from 'node:process'   // explicit import keeps ESLint (browser globals) happy
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// SECURITY: every VITE_* variable is copied into the public JS bundle, where
// anyone can read it. Only the names below are allowed; the build fails if any
// other VITE_* variable shows up (from frontend/.env or from Vercel's
// Environment Variables), so a secret can't be shipped to the browser by accident.
// Backend secrets (SMTP_PASSWORD, MQTT_PASSWORD, ...) belong in the Pi's .env only.
// VITE_VERCEL_OBSERVABILITY_CLIENT_CONFIG is injected by Vercel for its own
// analytics scripts on every build; it is not ours and not a secret.
const ALLOWED_PUBLIC_VARS = ['VITE_API_BASE_URL', 'VITE_VERCEL_OBSERVABILITY_CLIENT_CONFIG']

function checkPublicEnv(env) {
  const extra = Object.keys(env).filter((name) => !ALLOWED_PUBLIC_VARS.includes(name))
  if (extra.length) {
    throw new Error(
      `Unexpected public env var(s): ${extra.join(', ')}. ` +
      'Every VITE_* value is visible to anyone in the built JS. ' +
      'If it is not a secret, add it to ALLOWED_PUBLIC_VARS in vite.config.js; ' +
      'if it is a secret, remove it (and rotate it if it was ever deployed).'
    )
  }
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // loadEnv reads frontend/.env* files AND the process environment (how Vercel
  // passes its variables), keeping only names that start with VITE_
  checkPublicEnv(loadEnv(mode, process.cwd(), 'VITE_'))

  return {
    plugins: [react()],
  }
})
