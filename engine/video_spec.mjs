/**
 * PaceMaker — Model-Independent Procedural Video Creative Director & Hybrid Spec Validator.
 *
 * Supports two seamless modes while keeping `metrics_story.json` 100% immutable:
 *   1. Model-Independent Procedural Mode: Deterministically or randomly combines curated
 *      zero-purple palettes, generative canvas backdrops, motion choreography profiles,
 *      and format presets from a seed so every run produces a fresh, high-contrast video
 *      with zero LLM/API dependency.
 *   2. Hybrid Capable-Model Mode (--video-spec <file.json>): Accepts art direction authored
 *      by any capable coding agent / LLM / Hipster persona (custom palette tokens, backdrop
 *      parameters, declarative vector motifs, scene choreography, and pacing), sanitizes it
 *      fail-closed for privacy + contrast + zero-purple compliance, and merges it cleanly.
 */

import crypto from 'node:crypto';

export const VIDEO_FORMATS = Object.freeze({
  landscape: { id: 'landscape', width: 1920, height: 1080, label: 'LinkedIn Widescreen (16:9 · 1920×1080 · Zero Black Bars)' },
  square: { id: 'square', width: 1080, height: 1080, label: 'Square Cross-Platform (1:1 · 1080×1080)' },
  portrait: { id: 'portrait', width: 1080, height: 1350, label: 'Mobile Portrait Feed (4:5 · 1080×1350)' },
  reels: { id: 'reels', width: 1080, height: 1920, label: 'Vertical Reels / Shorts (9:16 · 1080×1920)' },
});

export const BACKDROP_TYPES = Object.freeze([
  'topographic-contours',
  'orbital-telemetry',
  'isometric-pulse-grid',
  'kinetic-beams',
  'horizon-waveform',
  'editorial-rings',
]);

export const CHOREOGRAPHY_PROFILES = Object.freeze({
  'editorial-glide': {
    id: 'editorial-glide',
    label: 'Editorial Glide',
    transition: 'slide-fade',
    transitionMs: 620,
    easing: 'cubicOut',
    staggerMs: 95,
    counterDurationMs: 1150,
    backdropSpeed: 0.75,
  },
  'kinetic-punch': {
    id: 'kinetic-punch',
    label: 'Kinetic Punch',
    transition: 'wipe-push',
    transitionMs: 480,
    easing: 'backOut',
    staggerMs: 70,
    counterDurationMs: 950,
    backdropSpeed: 1.15,
  },
  'blueprint-draft': {
    id: 'blueprint-draft',
    label: 'Blueprint Draft',
    transition: 'iris-reveal',
    transitionMs: 560,
    easing: 'quartOut',
    staggerMs: 85,
    counterDurationMs: 1050,
    backdropSpeed: 0.9,
  },
  'magazine-cut': {
    id: 'magazine-cut',
    label: 'Magazine Cut',
    transition: 'zoom-settle',
    transitionMs: 520,
    easing: 'expoOut',
    staggerMs: 80,
    counterDurationMs: 1000,
    backdropSpeed: 0.95,
  },
});

export const VIDEO_PALETTES = Object.freeze({
  'obsidian-brass': {
    id: 'obsidian-brass',
    mode: 'dark',
    bg: '#090a0c',
    bgSecondary: '#111419',
    panel: 'rgba(18, 21, 27, 0.90)',
    tile: 'rgba(26, 30, 38, 0.94)',
    border: 'rgba(244, 240, 230, 0.14)',
    ink: '#f4f0e6',
    inkSub: '#c2bcb0',
    inkMuted: '#8d877b',
    accent: '#e8b36b',
    accentSoft: 'rgba(232, 179, 107, 0.18)',
    secondary: '#5eb2ab',
    secondarySoft: 'rgba(94, 178, 171, 0.16)',
    tertiary: '#df8358',
    sand: '#c4b393',
    slate: '#7c8591',
    ctaText: '#090a0c',
  },
  'midnight-copper': {
    id: 'midnight-copper',
    mode: 'dark',
    bg: '#0b0e12',
    bgSecondary: '#131922',
    panel: 'rgba(17, 23, 32, 0.90)',
    tile: 'rgba(25, 33, 45, 0.94)',
    border: 'rgba(236, 240, 244, 0.14)',
    ink: '#f1f4f7',
    inkSub: '#b8c3cf',
    inkMuted: '#8391a0',
    accent: '#e6905c',
    accentSoft: 'rgba(230, 144, 92, 0.18)',
    secondary: '#52b7a8',
    secondarySoft: 'rgba(82, 183, 168, 0.16)',
    tertiary: '#e3bd6d',
    sand: '#c6baa3',
    slate: '#768596',
    ctaText: '#0b0e12',
  },
  'deep-forest-gold': {
    id: 'deep-forest-gold',
    mode: 'dark',
    bg: '#08100d',
    bgSecondary: '#101d17',
    panel: 'rgba(14, 26, 21, 0.90)',
    tile: 'rgba(21, 36, 29, 0.94)',
    border: 'rgba(236, 242, 232, 0.14)',
    ink: '#eff3ea',
    inkSub: '#b5c2b6',
    inkMuted: '#7f9183',
    accent: '#e4b760',
    accentSoft: 'rgba(228, 183, 96, 0.18)',
    secondary: '#5ec09c',
    secondarySoft: 'rgba(94, 192, 156, 0.16)',
    tertiary: '#de7f54',
    sand: '#c7bd9f',
    slate: '#73877e',
    ctaText: '#08100d',
  },
  'cobalt-amber': {
    id: 'cobalt-amber',
    mode: 'dark',
    bg: '#08111c',
    bgSecondary: '#101e31',
    panel: 'rgba(15, 27, 44, 0.90)',
    tile: 'rgba(21, 37, 58, 0.94)',
    border: 'rgba(232, 240, 250, 0.15)',
    ink: '#eef4fc',
    inkSub: '#b1c2d8',
    inkMuted: '#7c92ad',
    accent: '#f0b65a',
    accentSoft: 'rgba(240, 182, 90, 0.18)',
    secondary: '#5cb5e6',
    secondarySoft: 'rgba(92, 181, 230, 0.16)',
    tertiary: '#e27d58',
    sand: '#c9bfab',
    slate: '#73859c',
    ctaText: '#08111c',
  },
  'slate-terracotta': {
    id: 'slate-terracotta',
    mode: 'dark',
    bg: '#101214',
    bgSecondary: '#191d20',
    panel: 'rgba(24, 28, 32, 0.91)',
    tile: 'rgba(33, 38, 43, 0.94)',
    border: 'rgba(244, 239, 232, 0.14)',
    ink: '#f5f0e8',
    inkSub: '#c3bdb4',
    inkMuted: '#8d8880',
    accent: '#e5885c',
    accentSoft: 'rgba(229, 136, 92, 0.18)',
    secondary: '#6bb8a9',
    secondarySoft: 'rgba(107, 184, 169, 0.16)',
    tertiary: '#dfb96e',
    sand: '#cabda7',
    slate: '#808890',
    ctaText: '#101214',
  },
  'alabaster-editorial': {
    id: 'alabaster-editorial',
    mode: 'light',
    bg: '#f6f3ec',
    bgSecondary: '#ede6d8',
    panel: 'rgba(255, 253, 248, 0.95)',
    tile: '#f5f0e5',
    border: 'rgba(22, 21, 19, 0.15)',
    ink: '#161513',
    inkSub: '#4a463f',
    inkMuted: '#6d675c',
    accent: '#7d4b10',
    accentSoft: 'rgba(125, 75, 16, 0.12)',
    secondary: '#1f534c',
    secondarySoft: 'rgba(31, 83, 76, 0.12)',
    tertiary: '#9a431d',
    sand: '#7a684b',
    slate: '#5b6470',
    ctaText: '#fffdf8',
  },
  'ivory-slate-teal': {
    id: 'ivory-slate-teal',
    mode: 'light',
    bg: '#f3f6f7',
    bgSecondary: '#e5ecee',
    panel: 'rgba(252, 254, 254, 0.95)',
    tile: '#edf2f4',
    border: 'rgba(16, 28, 34, 0.14)',
    ink: '#101c22',
    inkSub: '#3d4f58',
    inkMuted: '#60737c',
    accent: '#185952',
    accentSoft: 'rgba(24, 89, 82, 0.12)',
    secondary: '#17527c',
    secondarySoft: 'rgba(23, 82, 124, 0.12)',
    tertiary: '#9e4d20',
    sand: '#746652',
    slate: '#566770',
    ctaText: '#fcfeff',
  },
  'warm-vellum-copper': {
    id: 'warm-vellum-copper',
    mode: 'light',
    bg: '#f7f2e9',
    bgSecondary: '#ece2d1',
    panel: 'rgba(255, 252, 246, 0.95)',
    tile: '#f3eadc',
    border: 'rgba(30, 22, 16, 0.14)',
    ink: '#1e1610',
    inkSub: '#514338',
    inkMuted: '#756457',
    accent: '#94431d',
    accentSoft: 'rgba(148, 67, 29, 0.12)',
    secondary: '#22594a',
    secondarySoft: 'rgba(34, 89, 74, 0.12)',
    tertiary: '#7d5212',
    sand: '#7b6851',
    slate: '#60666c',
    ctaText: '#fffcf6',
  },
});

const DARK_PALETTE_IDS = Object.freeze(
  Object.values(VIDEO_PALETTES).filter((p) => p.mode === 'dark').map((p) => p.id)
);
const LIGHT_PALETTE_IDS = Object.freeze(
  Object.values(VIDEO_PALETTES).filter((p) => p.mode === 'light').map((p) => p.id)
);

const HEX64_RE = /\b[0-9a-f]{64}\b/i;
const STATUS_RE = /\b(?:WATCH|ALERT|HEALTHY|GREEN|AMBER|BURNOUT_RISK)\b/;
const HOME_PATH_RE = /(?:\/Users\/|\/home\/|[A-Za-z]:\\Users\\)[A-Za-z0-9._-]+/;

/**
 * Deterministic 32-bit seeded PRNG (Mulberry32).
 */
export function createSeededRng(seedStr) {
  const hash = crypto.createHash('sha256').update(String(seedStr || 'pacemaker')).digest();
  let state = hash.readUInt32LE(0) || 0x9e3779b9;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pick(rng, arr) {
  return arr[Math.floor(rng() * arr.length) % arr.length];
}

/**
 * Reject purple/violet hues (245°–325° with saturation > 18%) to uphold PaceMaker's zero-purple craft gate.
 */
export function isPurpleHex(color) {
  const m = String(color || '').trim().match(/^#([0-9a-f]{6})$/i);
  if (!m) return false;
  const n = parseInt(m[1], 16);
  const r = ((n >> 16) & 255) / 255;
  const g = ((n >> 8) & 255) / 255;
  const b = (n & 255) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  if (d === 0) return false;
  const l = (max + min) / 2;
  const s = d / (1 - Math.abs(2 * l - 1));
  if (s < 0.18) return false;
  let h = 0;
  if (max === r) h = ((g - b) / d) % 6;
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  h = Math.round(h * 60);
  if (h < 0) h += 360;
  return h >= 245 && h <= 325;
}

function isSafeColorString(value) {
  if (typeof value !== 'string') return false;
  const s = value.trim();
  if (/^#[0-9a-f]{6}$/i.test(s)) return !isPurpleHex(s);
  if (/^rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+))?\s*\)$/i.test(s)) {
    return true;
  }
  return false;
}

function sanitizeText(value, maxLen = 140) {
  if (typeof value !== 'string') return null;
  let clean = value.replace(/\s+/g, ' ').trim();
  if (!clean) return null;
  if (HEX64_RE.test(clean) || STATUS_RE.test(clean) || HOME_PATH_RE.test(clean)) {
    return null;
  }
  if (clean.length > maxLen) clean = `${clean.slice(0, maxLen - 1).trim()}…`;
  return clean;
}

function sanitizeMotifs(motifs) {
  if (!Array.isArray(motifs)) return [];
  const validTypes = new Set(['ring', 'arc', 'grid', 'beam', 'dots', 'polyline', 'badge-seal']);
  const out = [];
  for (const raw of motifs.slice(0, 8)) {
    if (!raw || typeof raw !== 'object') continue;
    const type = String(raw.type || '').trim();
    if (!validTypes.has(type)) continue;
    const item = {
      type,
      x: Math.max(0, Math.min(1, Number(raw.x ?? 0.5))),
      y: Math.max(0, Math.min(1, Number(raw.y ?? 0.5))),
      size: Math.max(0.04, Math.min(0.95, Number(raw.size ?? 0.28))),
      opacity: Math.max(0.03, Math.min(0.45, Number(raw.opacity ?? 0.14))),
      speed: Math.max(-2.5, Math.min(2.5, Number(raw.speed ?? 0.4))),
      colorToken: ['accent', 'secondary', 'tertiary', 'ink'].includes(raw.colorToken)
        ? raw.colorToken
        : 'accent',
    };
    if (Array.isArray(raw.points) && raw.points.length >= 2) {
      item.points = raw.points
        .slice(0, 16)
        .filter((pt) => Array.isArray(pt) && pt.length >= 2)
        .map(([px, py]) => [
          Math.max(0, Math.min(1, Number(px) || 0)),
          Math.max(0, Math.min(1, Number(py) || 0)),
        ]);
    }
    out.push(item);
  }
  return out;
}

const DENSE_VISUAL_TYPES = new Set([
  'kpi_table',
  'improvement_areas',
  'executive_scorecard',
  'value_metrics',
  'habit_breakdown',
  'chronotype_rhythm',
  'governance_posture',
]);

/**
 * Generate a complete, self-contained, privacy-safe video_spec.json from metrics_story.json.
 * Optionally merges a model/Hipster-authored customSpec override (hybrid mode).
 */
export function generateVideoSpec(story, {
  style = null,
  format = 'landscape',
  seed = null,
  fps = 30,
  sceneSeconds = 6.5,
  customSpec = null,
} = {}) {
  const effectiveStyle = style || story?.meta?.style || 'social';
  const formatSpec = VIDEO_FORMATS[format] || VIDEO_FORMATS.landscape;
  const resolvedFps = Math.max(15, Math.min(60, Math.round(Number(fps) || 30)));
  const resolvedSceneSec = Math.max(2.0, Math.min(18, Number(sceneSeconds) || 6.5));

  let resolvedSeed;
  if (seed === 'random') {
    resolvedSeed = crypto.randomBytes(4).toString('hex');
  } else if (seed && String(seed).trim()) {
    resolvedSeed = String(seed).trim();
  } else {
    const baseHash = story?.meta?.metrics_story_sha256 || `${effectiveStyle}-${story?.meta?.window_label || 'all'}`;
    resolvedSeed = crypto.createHash('sha256').update(`${effectiveStyle}:${baseHash}`).digest('hex').slice(0, 8);
  }

  const rng = createSeededRng(`${effectiveStyle}:${resolvedSeed}`);
  const palettePool = effectiveStyle === 'corporate' ? LIGHT_PALETTE_IDS : DARK_PALETTE_IDS;
  const defaultPaletteId = pick(rng, palettePool);
  const defaultBackdrop = pick(rng, BACKDROP_TYPES);
  const defaultChoreoId = pick(rng, Object.keys(CHOREOGRAPHY_PROFILES));
  const defaultChoreo = CHOREOGRAPHY_PROFILES[defaultChoreoId];

  // Build baseline procedural spec
  const spec = {
    schema_version: '1.0.0',
    source: customSpec ? 'hybrid-model-directed' : 'procedural-model-independent',
    seed: resolvedSeed,
    style: effectiveStyle,
    format: formatSpec.id,
    width: formatSpec.width,
    height: formatSpec.height,
    fps: resolvedFps,
    introMs: Math.round(Math.min(3600, Math.max(2600, resolvedSceneSec * 490))),
    sceneMs: Math.round(resolvedSceneSec * 1000),
    denseSceneBonusMs: 1000,
    outroMs: Math.round(Math.min(4500, Math.max(3200, resolvedSceneSec * 615))),
    paletteId: defaultPaletteId,
    palette: { ...VIDEO_PALETTES[defaultPaletteId] },
    backdrop: {
      type: defaultBackdrop,
      density: Number((0.75 + rng() * 0.55).toFixed(2)),
      speed: Number((defaultChoreo.backdropSpeed * (0.85 + rng() * 0.3)).toFixed(2)),
      glowAngleDeg: Math.round(rng() * 360),
      grainOpacity: Number((0.025 + rng() * 0.02).toFixed(3)),
    },
    choreography: { ...defaultChoreo },
    typography: {
      display: 'Georgia, "Iowan Old Style", "Times New Roman", serif',
      sans: '-apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", system-ui, sans-serif',
      mono: '"SF Mono", ui-monospace, "JetBrains Mono", Menlo, monospace',
    },
    intro: {
      kicker: effectiveStyle === 'corporate'
        ? `${story?.meta?.window_label || 'Engineering'} · Executive Value Brief`
        : (effectiveStyle === 'personal'
          ? `${story?.meta?.window_label || 'Personal'} · Builder Habits & Wins`
          : `${story?.meta?.window_label || 'Year in Review'} · Verified Milestones`),
      headline: story?.social_story?.headline || `${story?.meta?.window_label || 'PaceMaker'} Briefing`,
      subline: story?.social_story?.subtitle || 'Audited directly from git history · zero self-reporting',
    },
    outro: {
      headline: effectiveStyle === 'corporate'
        ? 'Decision-Grade Engineering Telemetry'
        : (effectiveStyle === 'personal'
          ? 'Make Your Own Craft Visible'
          : 'Ship Faster Without Sacrificing Craft'),
      subline: '4-Layer Reconciled · Fail-Closed Privacy · Zero Self-Reporting Bias',
    },
    motifs: [],
    sceneOverrides: {},
  };

  // Merge optional model/Hipster creative direction spec with fail-closed validation
  if (customSpec && typeof customSpec === 'object') {
    if (customSpec.format && VIDEO_FORMATS[customSpec.format]) {
      const f = VIDEO_FORMATS[customSpec.format];
      spec.format = f.id;
      spec.width = f.width;
      spec.height = f.height;
    }
    if (customSpec.paletteId && VIDEO_PALETTES[customSpec.paletteId]) {
      spec.paletteId = customSpec.paletteId;
      spec.palette = { ...VIDEO_PALETTES[customSpec.paletteId] };
    }
    if (customSpec.palette && typeof customSpec.palette === 'object') {
      const p = customSpec.palette;
      if (p.mode === 'dark' || p.mode === 'light') spec.palette.mode = p.mode;
      for (const k of [
        'bg', 'bgSecondary', 'panel', 'tile', 'border', 'ink', 'inkSub', 'inkMuted',
        'accent', 'accentSoft', 'secondary', 'secondarySoft', 'tertiary', 'sand', 'slate', 'ctaText',
      ]) {
        if (isSafeColorString(p[k])) {
          spec.palette[k] = p[k].trim();
        }
      }
    }
    if (customSpec.backdrop && typeof customSpec.backdrop === 'object') {
      if (BACKDROP_TYPES.includes(customSpec.backdrop.type)) {
        spec.backdrop.type = customSpec.backdrop.type;
      }
      if (Number.isFinite(Number(customSpec.backdrop.density))) {
        spec.backdrop.density = Math.max(0.4, Math.min(1.8, Number(customSpec.backdrop.density)));
      }
      if (Number.isFinite(Number(customSpec.backdrop.speed))) {
        spec.backdrop.speed = Math.max(0.2, Math.min(2.0, Number(customSpec.backdrop.speed)));
      }
      if (Number.isFinite(Number(customSpec.backdrop.glowAngleDeg))) {
        spec.backdrop.glowAngleDeg = Math.round(Number(customSpec.backdrop.glowAngleDeg)) % 360;
      }
    }
    if (typeof customSpec.choreography === 'string' && CHOREOGRAPHY_PROFILES[customSpec.choreography]) {
      spec.choreography = { ...CHOREOGRAPHY_PROFILES[customSpec.choreography] };
    } else if (customSpec.choreography && typeof customSpec.choreography === 'object') {
      const baseChoreo = CHOREOGRAPHY_PROFILES[customSpec.choreography.id] || spec.choreography;
      spec.choreography = { ...baseChoreo };
      if (['slide-fade', 'wipe-push', 'iris-reveal', 'zoom-settle'].includes(customSpec.choreography.transition)) {
        spec.choreography.transition = customSpec.choreography.transition;
      }
      if (Number.isFinite(Number(customSpec.choreography.transitionMs))) {
        spec.choreography.transitionMs = Math.max(250, Math.min(1100, Math.round(Number(customSpec.choreography.transitionMs))));
      }
    }
    if (Number.isFinite(Number(customSpec.introMs))) {
      spec.introMs = Math.max(1200, Math.min(7000, Math.round(Number(customSpec.introMs))));
    }
    if (Number.isFinite(Number(customSpec.sceneMs))) {
      spec.sceneMs = Math.max(2000, Math.min(18000, Math.round(Number(customSpec.sceneMs))));
    }
    if (Number.isFinite(Number(customSpec.denseSceneBonusMs))) {
      spec.denseSceneBonusMs = Math.max(0, Math.min(5000, Math.round(Number(customSpec.denseSceneBonusMs))));
    }
    if (Number.isFinite(Number(customSpec.outroMs))) {
      spec.outroMs = Math.max(1500, Math.min(8000, Math.round(Number(customSpec.outroMs))));
    }
    if (customSpec.intro && typeof customSpec.intro === 'object') {
      const k = sanitizeText(customSpec.intro.kicker, 90);
      const h = sanitizeText(customSpec.intro.headline, 110);
      const s = sanitizeText(customSpec.intro.subline, 160);
      if (k) spec.intro.kicker = k;
      if (h) spec.intro.headline = h;
      if (s) spec.intro.subline = s;
    }
    if (customSpec.outro && typeof customSpec.outro === 'object') {
      const h = sanitizeText(customSpec.outro.headline, 100);
      const s = sanitizeText(customSpec.outro.subline, 160);
      if (h) spec.outro.headline = h;
      if (s) spec.outro.subline = s;
    }
    if (Array.isArray(customSpec.motifs)) {
      spec.motifs = sanitizeMotifs(customSpec.motifs);
    }
    if (customSpec.sceneOverrides && typeof customSpec.sceneOverrides === 'object') {
      const cleanOverrides = {};
      for (const [sceneId, ov] of Object.entries(customSpec.sceneOverrides)) {
        if (!ov || typeof ov !== 'object') continue;
        const entry = {};
        if (['slide-fade', 'wipe-push', 'iris-reveal', 'zoom-settle'].includes(ov.transition)) {
          entry.transition = ov.transition;
        }
        if (BACKDROP_TYPES.includes(ov.backdrop)) {
          entry.backdrop = ov.backdrop;
        }
        const kicker = sanitizeText(ov.kickerNote, 80);
        if (kicker) entry.kickerNote = kicker;
        if (Number.isFinite(Number(ov.durationMs))) {
          entry.durationMs = Math.max(2000, Math.min(18000, Math.round(Number(ov.durationMs))));
        }
        if (Object.keys(entry).length > 0) cleanOverrides[sceneId] = entry;
      }
      spec.sceneOverrides = cleanOverrides;
    }
    if (typeof customSpec.directorName === 'string') {
      const dn = sanitizeText(customSpec.directorName, 60);
      if (dn) spec.directorName = dn;
    }
  }

  // Personal style must NEVER contain FTE anywhere in intro/outro overrides
  if (effectiveStyle === 'personal') {
    for (const block of [spec.intro, spec.outro]) {
      for (const key of Object.keys(block)) {
        if (typeof block[key] === 'string' && /\bFTE\b/i.test(block[key])) {
          block[key] = block[key].replace(/\bFTE\b/gi, 'pace');
        }
      }
    }
  }

  const cardsList = Array.isArray(story?.social_story?.cards) ? story.social_story.cards : [];
  let slidesTotalMs = 0;
  if (cardsList.length > 0) {
    for (const card of cardsList) {
      const ovDur = spec.sceneOverrides?.[card.id]?.durationMs;
      if (Number.isFinite(Number(ovDur))) {
        slidesTotalMs += Number(ovDur);
      } else {
        const isDense = DENSE_VISUAL_TYPES.has(card?.visual?.type || '');
        slidesTotalMs += spec.sceneMs + (isDense ? spec.denseSceneBonusMs : 0);
      }
    }
  } else {
    slidesTotalMs = 7 * spec.sceneMs;
  }
  spec.totalDurationMs = spec.introMs + slidesTotalMs + spec.outroMs;

  return spec;
}

/**
 * Helper describing the JSON schema an agent / capable model / Hipster persona can author
 * to direct a novel bespoke video without ever touching verified numbers in metrics_story.json.
 */
export function getVideoSpecGuide() {
  return {
    description:
      'Optional creative direction JSON (--video-spec) authored by any capable LLM or Hipster persona. Controls palette, generative canvas backdrop, vector motifs, transition choreography, and intro/outro copy while keeping metrics_story.json numbers 100% immutable.',
    formats: Object.keys(VIDEO_FORMATS),
    palettes: Object.keys(VIDEO_PALETTES),
    backdrops: [...BACKDROP_TYPES],
    choreographies: Object.keys(CHOREOGRAPHY_PROFILES),
    motifTypes: ['ring', 'arc', 'grid', 'beam', 'dots', 'polyline', 'badge-seal'],
    guardrails: [
      'Zero purple/violet hex colors (245-325 deg hue rejected automatically).',
      'Zero 64-hex SHA-256 hashes, home paths, or internal status words (WATCH/ALERT/HEALTHY/BURNOUT_RISK).',
      'Zero FTE references allowed in --style personal.',
    ],
  };
}
