// packages/dashboard/tailwind.config.js
// Semantic theme for IBCP-SCADA. Values live in src/app/globals.css as RGB
// triplets; this file only gives them names. Components use the names
// (bg-surface, text-ink-muted, border-line, bg-crit) — never bg-slate-900.
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    // src/lib holds class maps (severity, navigation accents) that the old
    // globs missed, so those classes were never generated.
    './src/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        surface: {
          DEFAULT: token('surface'),
          alt: token('surface-alt'),
          sunken: token('surface-sunken'),
        },
        line: {
          DEFAULT: token('line'),
          strong: token('line-strong'),
        },
        ink: {
          DEFAULT: token('ink'),
          muted: token('ink-muted'),
          subtle: token('ink-subtle'),
        },
        brand: {
          DEFAULT: token('brand'),
          hover: token('brand-hover'),
          soft: token('brand-soft'),
          on: token('brand-on'),
        },
        ok: { DEFAULT: token('ok'), soft: token('ok-soft') },
        warn: { DEFAULT: token('warn'), soft: token('warn-soft') },
        crit: { DEFAULT: token('crit'), soft: token('crit-soft') },
        info: { DEFAULT: token('info'), soft: token('info-soft') },
        sev: {
          normal: { DEFAULT: token('sev-normal'), soft: token('sev-normal-soft') },
          moderate: { DEFAULT: token('sev-moderate'), soft: token('sev-moderate-soft') },
          stressed: { DEFAULT: token('sev-stressed'), soft: token('sev-stressed-soft') },
          warning: { DEFAULT: token('sev-warning'), soft: token('sev-warning-soft') },
          severe: { DEFAULT: token('sev-severe'), soft: token('sev-severe-soft') },
          critical: { DEFAULT: token('sev-critical'), soft: token('sev-critical-soft') },
        },
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      fontSize: {
        // One scale. Left column is the name used in components.
        // 14px is the floor for meaningful text; body sits at 17-18px so the
        // console stays legible from the back of a projector room.
        micro: ['0.8125rem', { lineHeight: '1.4', letterSpacing: '0.06em' }], // uppercase labels (~14px)
        caption: ['0.875rem', { lineHeight: '1.5' }],                         // helper text (~15px)
        xs: ['0.875rem', { lineHeight: '1.5' }],                              // dense rows (~15px)
        sm: ['1rem', { lineHeight: '1.5' }],                                  // body / table (~17px)
        base: ['1.0625rem', { lineHeight: '1.6' }],                           // prose (~18px)
        lead: ['1.1875rem', { lineHeight: '1.6' }],                           // intro (~20px)
        h3: ['1.25rem', { lineHeight: '1.4', letterSpacing: '-0.005em' }],    // ~21px
        h2: ['1.5rem', { lineHeight: '1.35', letterSpacing: '-0.01em' }],     // ~26px
        h1: ['2rem', { lineHeight: '1.3', letterSpacing: '-0.015em' }],       // ~34px
        metric: ['2.25rem', { lineHeight: '1.1', letterSpacing: '-0.02em' }], // KPI value (~38px)
      },
      borderRadius: {
        DEFAULT: '6px',
        sm: '4px',
        md: '6px',
        lg: '8px',
        xl: '10px',
      },
      boxShadow: {
        // On the tinted canvas a hairline border carries elevation on its
        // own; cards stay flat. Only detached surfaces (menus, popovers)
        // get a shadow.
        card: 'none',
        pop: '0 8px 24px rgb(36 52 49 / 0.14), 0 2px 6px rgb(36 52 49 / 0.08)',
      },
      transitionDuration: {
        DEFAULT: '150ms',
      },
    },
  },
  plugins: [],
}
