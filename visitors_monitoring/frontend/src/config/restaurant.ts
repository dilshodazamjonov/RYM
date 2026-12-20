/**
 * Restaurant configuration (Stage 8F). Each restaurant gets its own RYM installation; this file is
 * the one place to set its name, logo and which existing features are switched on. Name and logo
 * can also be set at build time with VITE_RESTAURANT_NAME and VITE_RESTAURANT_LOGO (a URL or a path
 * under public/). No tenancy, registration or administration lives in the frontend.
 */
export interface RestaurantConfig {
  name: string
  /** Logo image URL; null shows the RYM word mark only. */
  logoUrl: string | null
  features: {
    /** Staff role: floor tasks. */
    staff: boolean
    /** Manager role: overview. */
    manager: boolean
    /** Kept for configuration compatibility; Replay is no longer a navigation tab. */
    replay: boolean
    /** "Start shift": the scripted cleaning workflow on the dining-hall run. */
    shiftReplay: boolean
  }
  /** Where each role starts: the first run the API has wins; otherwise the offline view opens. */
  home: { run: string; camera: string }[]
}

const env = import.meta.env as Record<string, string | undefined>

export const RESTAURANT: RestaurantConfig = {
  name: env.VITE_RESTAURANT_NAME?.trim() || 'RYM',
  logoUrl: env.VITE_RESTAURANT_LOGO?.trim() || null,
  features: { staff: true, manager: true, replay: true, shiftReplay: true },
  home: [
    { run: 's4c_main_D_botsort_R', camera: 'G421' },
    { run: 'syn_cafe_sample', camera: 'S901' },
  ],
}
