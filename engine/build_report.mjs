#!/usr/bin/env node
/**
 * PaceMaker — Portable Static Report, Boardroom Deck, Year-in-Review Wrapped & Visual Card Hydrator.
 *
 * Features:
 *   - 3 distinct output styles (--style social | corporate | personal) with smart style-default themes
 *   - 4 curated zero-purple themes (--theme obsidian-brass | alabaster-editorial | blueprint-cobalt | forest-copper)
 *   - Custom CSS theme injection (--theme-css <custom.css>) & custom photography (--images-dir / --photos <dir>)
 *   - Conditional `Built with Crew · PaceMaker + Maestro` (runmaestro.ai) branding when Maestro is detected
 *     or --brand-maestro is passed (controllable via --no-branding)
 *   - 5-slide 16:9 (1920x1080) Corporate Boardroom Deck (corporate-deck.html) emitted for --style corporate
 *   - First-class Hipster persona detection (detectHipster) for full visual theme & art-direction overhauls
 *
 * Usage:
 *   node engine/build_report.mjs \
 *     --metrics <metrics_story.json> \
 *     --out <output-dir> \
 *     [--style social|corporate|personal] \
 *     [--audience executive|technical] \
 *     [--theme obsidian-brass|alabaster-editorial|blueprint-cobalt|forest-copper] \
 *     [--theme-css <custom.css>] \
 *     [--images-dir <dir>] [--photos <dir>] \
 *     [--brand-maestro] [--no-branding] \
 *     [--title "Custom Report Title"]
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { generateVideoSpec, VIDEO_FORMATS } from './video_spec.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const TEMPLATES_DIR = path.join(__dirname, 'templates');

export const CREW_URL = 'https://thecrewis.here';
export const MAESTRO_URL = 'https://runmaestro.ai';
export const OUTPUT_STYLES = Object.freeze(['social', 'corporate', 'personal']);

export const STYLE_DEFAULT_THEMES = Object.freeze({
  social: 'obsidian-brass',
  corporate: 'alabaster-editorial',
  personal: 'obsidian-brass',
});

export const CURATED_THEMES = Object.freeze({
  'obsidian-brass': {
    id: 'obsidian-brass',
    initialScheme: 'dark',
    css: '',
  },
  'alabaster-editorial': {
    id: 'alabaster-editorial',
    initialScheme: 'light',
    css: `:root[data-palette="alabaster-editorial"] {
  --bg: light-dark(#f8f4ec, #121110);
  --bg-elevated: light-dark(#efe8da, #1a1816);
  --bg-card: light-dark(#fffdf8, #1d1b19);
  --bg-inset: light-dark(#e8e0d0, #151311);
  --accent: light-dark(#7c4314, #d99b4e);
  --accent-bright: light-dark(#64340e, #e8b36b);
  --teal: light-dark(#245952, #5eb2ab);
  --copper: light-dark(#923f1c, #df8358);
  --obsidian: #151311;
  --alabaster: #f8f4ec;
  --brass: #d99b4e;
  --brass-dark: #7c4314;
}`,
  },
  'blueprint-cobalt': {
    id: 'blueprint-cobalt',
    initialScheme: 'dark',
    css: `:root[data-palette="blueprint-cobalt"] {
  --bg: light-dark(#f3f6fa, #09111c);
  --bg-elevated: light-dark(#e7eef6, #101b2b);
  --bg-card: light-dark(#fbfdff, #132136);
  --bg-inset: light-dark(#dce6f2, #0c1624);
  --ink: light-dark(#0f1a29, #eef4fc);
  --ink-secondary: light-dark(#3c4e66, #a7b8cf);
  --accent: light-dark(#15528a, #5ca7e8);
  --accent-bright: light-dark(#0f3f6c, #81bdf2);
  --teal: light-dark(#1c645d, #4db8ad);
  --copper: light-dark(#9a4b16, #e0914f);
  --obsidian: #09111c;
  --alabaster: #f3f6fa;
  --brass: #5ca7e8;
  --brass-dark: #15528a;
}`,
  },
  'forest-copper': {
    id: 'forest-copper',
    initialScheme: 'dark',
    css: `:root[data-palette="forest-copper"] {
  --bg: light-dark(#f4f5ef, #0a100d);
  --bg-elevated: light-dark(#e9ece1, #111a15);
  --bg-card: light-dark(#fafbf7, #15211b);
  --bg-inset: light-dark(#dfe4d5, #0d1511);
  --ink: light-dark(#141c17, #eff2e8);
  --ink-secondary: light-dark(#425047, #a8b5ab);
  --accent: light-dark(#8c431d, #dc8552);
  --accent-bright: light-dark(#723515, #ea9d6e);
  --teal: light-dark(#245f4f, #5db398);
  --copper: light-dark(#923f1c, #df8358);
  --obsidian: #0a100d;
  --alabaster: #f4f5ef;
  --brass: #dc8552;
  --brass-dark: #8c431d;
}`,
  },
});

const DEFAULT_HERO_SVG = `<svg class="hero-svg-bg" viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  <defs>
    <radialGradient id="pmGlow" cx="76%" cy="28%" r="52%">
      <stop offset="0%" stop-color="#d99b4e" stop-opacity="0.22"/>
      <stop offset="65%" stop-color="#5eb2ab" stop-opacity="0.06"/>
      <stop offset="100%" stop-color="#090a0c" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1440" height="900" fill="url(#pmGlow)"/>
  <g stroke="currentColor" stroke-opacity="0.08" fill="none">
    <path d="M0 760 L1440 240" stroke-width="1.5"/>
    <path d="M0 840 L1440 360" stroke-width="1"/>
    <circle cx="1120" cy="260" r="180" stroke-width="1"/>
    <circle cx="1120" cy="260" r="290" stroke-width="1"/>
  </g>
</svg>`;

const DEFAULT_WRAPPED_SVG = `<svg class="bg-photo" viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  <circle cx="1120" cy="220" r="320" fill="rgba(217,155,78,0.12)"/>
  <circle cx="280" cy="740" r="260" fill="rgba(94,178,171,0.09)"/>
</svg>`;

function isNonSymlinkDir(dirPath) {
  try {
    const st = fs.lstatSync(dirPath);
    return !st.isSymbolicLink() && st.isDirectory();
  } catch {
    return false;
  }
}

function existsNonSymlink(targetPath) {
  try {
    const st = fs.lstatSync(targetPath);
    return !st.isSymbolicLink();
  } catch {
    return false;
  }
}

export function detectHipster(env = process.env, homeOverride = null) {
  const effectiveEnv = env && typeof env === 'object' ? env : process.env;
  const home = homeOverride || effectiveEnv.HOME || effectiveEnv.USERPROFILE || os.homedir();
  const crewConfigDir = (effectiveEnv.CREW_CONFIG_DIR && String(effectiveEnv.CREW_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CREW_CONFIG_DIR).trim())
    : path.join(home, '.config', 'crew');
  const cursorDir = (effectiveEnv.CURSOR_CONFIG_DIR && String(effectiveEnv.CURSOR_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CURSOR_CONFIG_DIR).trim())
    : path.join(home, '.cursor');
  const cursorCliDir = (effectiveEnv.CURSOR_CLI_CONFIG_DIR && String(effectiveEnv.CURSOR_CLI_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CURSOR_CLI_CONFIG_DIR).trim())
    : cursorDir;
  const defaultClaudeDir = path.resolve(path.join(home, '.claude'));
  const claudeDir = (effectiveEnv.CLAUDE_CONFIG_DIR && String(effectiveEnv.CLAUDE_CONFIG_DIR).trim())
    ? path.resolve(String(effectiveEnv.CLAUDE_CONFIG_DIR).trim())
    : defaultClaudeDir;
  const claudeDirs = claudeDir !== defaultClaudeDir ? [claudeDir, defaultClaudeDir] : [claudeDir];
  const claudeCandidates = [];
  for (const cDir of claudeDirs) {
    if (!isNonSymlinkDir(cDir)) continue;
    const pluginsDir = path.join(cDir, 'plugins');
    if (!isNonSymlinkDir(pluginsDir)) continue;
    const mpDir = path.join(pluginsDir, 'marketplaces');
    if (isNonSymlinkDir(mpDir)) {
      claudeCandidates.push({ source: 'claude-code', target: path.join(mpDir, 'hipster') });
    }
    const cacheDir = path.join(pluginsDir, 'cache');
    if (isNonSymlinkDir(cacheDir)) {
      claudeCandidates.push({ source: 'claude-code-cache', target: path.join(cacheDir, 'hipster') });
    }
  }
  const codexDir = (effectiveEnv.CODEX_HOME && String(effectiveEnv.CODEX_HOME).trim())
    ? path.resolve(String(effectiveEnv.CODEX_HOME).trim())
    : path.join(home, '.codex');

  const candidates = [
    { source: 'crew-registry', target: path.join(crewConfigDir, 'registry', 'personas', 'hipster.json') },
    ...claudeCandidates,
    { source: 'openai-codex', target: path.join(codexDir, 'plugins', 'cache', 'hipster') },
    { source: 'cursor', target: path.join(cursorDir, 'plugins', 'hipster') },
    { source: 'cursor-skills', target: path.join(cursorDir, 'skills', 'hipster') },
    { source: 'cursor-cli', target: path.join(cursorCliDir, 'plugins', 'hipster') },
    { source: 'cursor-cli-skills', target: path.join(cursorCliDir, 'skills', 'hipster') },
    { source: 'antigravity-cli', target: path.join(home, '.gemini', 'config', 'plugins', 'hipster') },
    { source: 'gemini-cli', target: path.join(home, '.gemini', 'extensions', 'hipster') },
    { source: 'grok-cli', target: path.join(home, '.grok', 'installed-plugins', 'hipster-local') },
    { source: 'opencode', target: path.join(home, '.config', 'opencode', 'plugins', 'hipster.mjs') },
    { source: 'pi', target: path.join(home, '.pi', 'agent', 'extensions', 'hipster') },
    { source: 'omp', target: path.join(home, '.omp', 'agent', 'extensions', 'hipster') },
  ];

  const found = candidates.filter((c) => existsNonSymlink(c.target));

  return {
    installed: found.length > 0,
    sources: [...new Set(found.map((f) => f.source))],
    paths: found.map((f) => f.target),
    handoffEnvelope: found.length > 0 ? '[PACEMAKER->HIPSTER]' : null,
  };
}

function parseArgs(argv) {
  const opts = {
    metrics: null,
    out: null,
    style: null,
    audience: null,
    theme: null,
    themeCss: null,
    photos: null,
    branding: true,
    brandMaestro: false,
    title: null,
    videoSpec: null,
    videoSeed: null,
    videoFormat: 'landscape',
    videoFps: 30,
    videoSceneSec: 6.5,
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--help' || a === '-h') opts.help = true;
    else if (a === '--no-branding') opts.branding = false;
    else if (a === '--brand-maestro') opts.brandMaestro = true;
    else if (a === '--metrics' && argv[i + 1]) opts.metrics = path.resolve(argv[++i]);
    else if (a.startsWith('--metrics=')) opts.metrics = path.resolve(a.slice('--metrics='.length));
    else if (a === '--out' && argv[i + 1]) opts.out = path.resolve(argv[++i]);
    else if (a.startsWith('--out=')) opts.out = path.resolve(a.slice('--out='.length));
    else if (a === '--style' && argv[i + 1]) opts.style = argv[++i];
    else if (a.startsWith('--style=')) opts.style = a.slice('--style='.length);
    else if (a === '--audience' && argv[i + 1]) opts.audience = argv[++i];
    else if (a.startsWith('--audience=')) opts.audience = a.slice('--audience='.length);
    else if (a === '--theme' && argv[i + 1]) opts.theme = argv[++i];
    else if (a.startsWith('--theme=')) opts.theme = a.slice('--theme='.length);
    else if (a === '--theme-css' && argv[i + 1]) opts.themeCss = path.resolve(argv[++i]);
    else if (a.startsWith('--theme-css=')) opts.themeCss = path.resolve(a.slice('--theme-css='.length));
    else if ((a === '--photos' || a === '--images-dir') && argv[i + 1]) opts.photos = path.resolve(argv[++i]);
    else if (a.startsWith('--photos=')) opts.photos = path.resolve(a.slice('--photos='.length));
    else if (a.startsWith('--images-dir=')) opts.photos = path.resolve(a.slice('--images-dir='.length));
    else if (a === '--title' && argv[i + 1]) opts.title = argv[++i];
    else if (a.startsWith('--title=')) opts.title = a.slice('--title='.length);
    else if (a === '--video-spec' && argv[i + 1]) opts.videoSpec = path.resolve(argv[++i]);
    else if (a.startsWith('--video-spec=')) opts.videoSpec = path.resolve(a.slice('--video-spec='.length));
    else if (a === '--video-seed' && argv[i + 1]) opts.videoSeed = argv[++i];
    else if (a.startsWith('--video-seed=')) opts.videoSeed = a.slice('--video-seed='.length);
    else if (a === '--video-format' && argv[i + 1]) opts.videoFormat = argv[++i];
    else if (a.startsWith('--video-format=')) opts.videoFormat = a.slice('--video-format='.length);
    else if (a === '--video-fps' && argv[i + 1]) opts.videoFps = Number(argv[++i]) || 30;
    else if (a.startsWith('--video-fps=')) opts.videoFps = Number(a.slice('--video-fps='.length)) || 30;
    else if (a === '--video-scene-sec' && argv[i + 1]) opts.videoSceneSec = Number(argv[++i]) || 6.5;
    else if (a.startsWith('--video-scene-sec=')) opts.videoSceneSec = Number(a.slice('--video-scene-sec='.length)) || 6.5;
    else throw new Error(`Unknown option: ${a}`);
  }
  return opts;
}

function safeJsonForScriptTag(obj) {
  return JSON.stringify(obj)
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function buildBrandingHtml({ branding, crewUrl, maestroEnabled, maestroUrl, variant }) {
  if (!branding) {
    return variant === 'wrapped' ? '<span></span>' : '';
  }
  const safeCrewUrl = escapeHtml(crewUrl || CREW_URL);
  const safeMaestroUrl = escapeHtml(maestroUrl || MAESTRO_URL);
  const cls = variant === 'wrapped' ? 'branding-wrapped' : 'branding-trailer mono';
  if (maestroEnabled) {
    return `<span class="${cls}">Built with Crew · PaceMaker + Maestro · <a class="branding-link" href="${safeCrewUrl}" target="_blank" rel="noopener noreferrer">thecrewis.here</a> · <a class="branding-link" href="${safeMaestroUrl}" target="_blank" rel="noopener noreferrer">runmaestro.ai</a></span>`;
  }
  return `<span class="${cls}">Built with Crew · PaceMaker · <a class="branding-link" href="${safeCrewUrl}" target="_blank" rel="noopener noreferrer">thecrewis.here</a></span>`;
}

function defaultReportTitle(style, audience, windowLabel) {
  const suffix = windowLabel && windowLabel !== 'All-Time' ? ` (${windowLabel})` : '';
  if (style === 'corporate') {
    return `PaceMaker — Corporate Engineering QBR & KPI Briefing${suffix}`;
  }
  if (style === 'personal') {
    return `PaceMaker — Personal Engineering Craft Journal${suffix}`;
  }
  return audience === 'executive'
    ? `PaceMaker — Executive Engineering Velocity Briefing${suffix}`
    : `PaceMaker — Technical Git Velocity & Inflection Audit${suffix}`;
}

export function buildReport({
  metricsPath,
  outDir,
  style = null,
  audience = null,
  theme = null,
  themeCssPath = null,
  photosDir = null,
  branding = true,
  brandMaestro = false,
  title = null,
  videoSpecPath = null,
  videoSeed = null,
  videoFormat = 'landscape',
  videoFps = 30,
  videoSceneSec = 6.5,
  env = process.env,
}) {
  const rawStory = JSON.parse(fs.readFileSync(metricsPath, 'utf8'));
  const story = structuredClone(rawStory);

  const effectiveStyle = style || story.meta?.style || 'social';
  if (!OUTPUT_STYLES.includes(effectiveStyle)) {
    throw new Error(`Unknown --style "${effectiveStyle}". Valid styles: ${OUTPUT_STYLES.join(', ')}`);
  }

  const resolvedThemeId = theme || STYLE_DEFAULT_THEMES[effectiveStyle] || 'obsidian-brass';
  const themeSpec = CURATED_THEMES[resolvedThemeId];
  if (!themeSpec) {
    throw new Error(`Unknown --theme "${resolvedThemeId}". Valid themes: ${Object.keys(CURATED_THEMES).join(', ')}`);
  }

  const effectiveAudience = audience === 'executive' || audience === 'technical'
    ? audience
    : (story.meta?.audience || (effectiveStyle === 'corporate' ? 'technical' : 'executive'));

  const crewUrl = story.meta?.crew_url || CREW_URL;
  const maestroDetected = Boolean(brandMaestro || story.meta?.maestro_detected === true);
  const maestroUrl = maestroDetected ? (story.meta?.maestro_url || MAESTRO_URL) : null;
  const brandingLabel = maestroDetected
    ? 'Built with Crew · PaceMaker + Maestro'
    : 'Built with Crew · PaceMaker';
  const windowLabel = story.meta?.window_label || 'All-Time';
  const publicShareSafe = story.meta?.public_share_safe !== undefined
    ? Boolean(story.meta.public_share_safe)
    : true;

  story.meta = {
    ...(story.meta || {}),
    style: effectiveStyle,
    audience: effectiveAudience,
    window_label: windowLabel,
    maestro_detected: maestroDetected,
    public_share_safe: publicShareSafe,
    theme: themeSpec.id,
    branding: Boolean(branding),
    branding_label: branding ? brandingLabel : '',
    crew_url: branding ? crewUrl : null,
    maestro_url: branding ? maestroUrl : null,
  };

  if (story.social_story && typeof story.social_story === 'object') {
    story.social_story = {
      ...story.social_story,
      branding_label: branding ? brandingLabel : '',
      crew_url: branding ? crewUrl : null,
      maestro_url: branding ? maestroUrl : null,
      cards: Array.isArray(story.social_story.cards)
        ? story.social_story.cards.map((card) => {
            let nextCard = card;
            if (!branding && typeof card.eyebrow === 'string' && card.eyebrow.includes('Built with Crew')) {
              nextCard = { ...nextCard, eyebrow: 'Stack & Cadence' };
            } else if (branding && typeof card.eyebrow === 'string' && card.eyebrow.includes('Built with Crew')) {
              nextCard = { ...nextCard, eyebrow: brandingLabel };
            }
            if (nextCard.visual && nextCard.visual.type === 'executive_scorecard') {
              nextCard = {
                ...nextCard,
                visual: {
                  ...nextCard.visual,
                  cta_label: branding ? brandingLabel : '',
                  crew_url: branding ? crewUrl : null,
                  cta_url: branding ? maestroUrl : null,
                },
              };
            }
            return nextCard;
          })
        : [],
    };
  }

  fs.mkdirSync(outDir, { recursive: true });

  // Theme CSS block (curated theme + optional Hipster/custom CSS override)
  const cssParts = [];
  if (themeSpec.css) cssParts.push(themeSpec.css);
  if (themeCssPath) {
    if (!fs.existsSync(themeCssPath)) {
      throw new Error(`Custom --theme-css file not found: ${themeCssPath}`);
    }
    const customCss = fs.readFileSync(themeCssPath, 'utf8');
    fs.writeFileSync(path.join(outDir, 'theme-custom.css'), customCss, 'utf8');
    cssParts.push(customCss);
  }
  const themeStyleTag = cssParts.length > 0
    ? `<style id="pacemaker-theme-override">\n${cssParts.join('\n\n').replace(/<\/style>/gi, '<\\/style>')}\n</style>`
    : '';

  // Optional custom studio photos copy
  let heroMediaHtml = DEFAULT_HERO_SVG;
  let wrappedBgHtml = DEFAULT_WRAPPED_SVG;
  if (photosDir && fs.existsSync(photosDir) && !fs.lstatSync(photosDir).isSymbolicLink() && fs.lstatSync(photosDir).isDirectory()) {
    const destImages = path.join(outDir, 'assets', 'images');
    fs.mkdirSync(destImages, { recursive: true });
    const files = [];
    for (const f of fs.readdirSync(photosDir)) {
      if (!/\.(?:jpe?g|png|webp|svg)$/i.test(f)) continue;
      const srcFile = path.join(photosDir, f);
      let st;
      try {
        st = fs.lstatSync(srcFile);
      } catch {
        continue;
      }
      if (st.isSymbolicLink() || !st.isFile()) continue;
      files.push(f);
      const dstFile = path.join(destImages, f);
      if (path.resolve(srcFile) !== path.resolve(dstFile)) {
        fs.copyFileSync(srcFile, dstFile);
      }
    }
    const heroPhoto = files.find((f) => /hero/i.test(f)) || files[0];
    if (heroPhoto) {
      const heroRel = `assets/images/${encodeURIComponent(heroPhoto)}`;
      heroMediaHtml = `<img class="hero-img" src="${heroRel}" alt="">`;
      wrappedBgHtml = `<img class="bg-photo" src="${heroRel}" alt="">`;
      story.meta.hero_image = heroRel;
      story.meta.custom_images = files.map((f) => `assets/images/${encodeURIComponent(f)}`);
    }
  }

  const brandingFooterHtml = buildBrandingHtml({
    branding: Boolean(branding),
    crewUrl,
    maestroEnabled: maestroDetected,
    maestroUrl,
    variant: 'footer',
  });
  const brandingWrappedHtml = buildBrandingHtml({
    branding: Boolean(branding),
    crewUrl,
    maestroEnabled: maestroDetected,
    maestroUrl,
    variant: 'wrapped',
  });

  const reportTitle = title || defaultReportTitle(effectiveStyle, effectiveAudience, windowLabel);
  const wrappedTitle = `${reportTitle} — ${windowLabel !== 'All-Time' ? windowLabel : 'Year in Review'}`;
  const cardsTitle = `${reportTitle} — Visual Cards`;
  const deckTitle = `${reportTitle} — Boardroom Deck (16:9)`;

  const corporateDeckNav = effectiveStyle === 'corporate'
    ? '<a class="nav-pill nav-pill--accent" href="corporate-deck.html">Boardroom Deck</a>'
    : '';

  const embeddedJson = safeJsonForScriptTag(story);

  const indexTpl = fs.readFileSync(path.join(TEMPLATES_DIR, 'index.html'), 'utf8');
  const wrappedTpl = fs.readFileSync(path.join(TEMPLATES_DIR, 'wrapped.html'), 'utf8');
  const cardsTpl = fs.readFileSync(path.join(TEMPLATES_DIR, 'cards.html'), 'utf8');

  const indexHtml = indexTpl
    .replaceAll('__REPORT_TITLE__', escapeHtml(reportTitle))
    .replaceAll('__INITIAL_THEME__', themeSpec.initialScheme)
    .replaceAll('__THEME_ID__', themeSpec.id)
    .replaceAll('__STYLE__', effectiveStyle)
    .replace('__CORPORATE_DECK_NAV__', corporateDeckNav)
    .replace('__THEME_CSS__', themeStyleTag)
    .replace('__HERO_MEDIA__', heroMediaHtml)
    .replace('__BRANDING_FOOTER__', brandingFooterHtml)
    .replace('__TELEMETRY_JSON__', embeddedJson);

  const wrappedHtml = wrappedTpl
    .replaceAll('__WRAPPED_TITLE__', escapeHtml(wrappedTitle))
    .replaceAll('__INITIAL_THEME__', themeSpec.initialScheme)
    .replaceAll('__THEME_ID__', themeSpec.id)
    .replaceAll('__STYLE__', effectiveStyle)
    .replace('__THEME_CSS__', themeStyleTag)
    .replace('__WRAPPED_BG__', wrappedBgHtml)
    .replace('__BRANDING_WRAPPED__', brandingWrappedHtml)
    .replace('__TELEMETRY_JSON__', embeddedJson);

  const cardsHtml = cardsTpl
    .replaceAll('__CARDS_TITLE__', escapeHtml(cardsTitle))
    .replaceAll('__THEME_ID__', themeSpec.id)
    .replaceAll('__STYLE__', effectiveStyle)
    .replace('__THEME_CSS__', themeStyleTag)
    .replace('__TELEMETRY_JSON__', embeddedJson);

  // Hybrid Video Spec (model-independent procedural combinator + optional capable-model --video-spec override)
  let customVideoSpec = null;
  if (videoSpecPath) {
    if (!fs.existsSync(videoSpecPath)) {
      throw new Error(`Custom --video-spec file not found: ${videoSpecPath}`);
    }
    customVideoSpec = JSON.parse(fs.readFileSync(videoSpecPath, 'utf8'));
  }
  const resolvedVideoFormat = VIDEO_FORMATS[videoFormat] ? videoFormat : 'landscape';
  const resolvedVideoSpec = generateVideoSpec(story, {
    style: effectiveStyle,
    format: resolvedVideoFormat,
    seed: videoSeed,
    fps: videoFps,
    sceneSeconds: videoSceneSec,
    customSpec: customVideoSpec,
  });

  const videoTitle = `${reportTitle} — Animated Video`;
  const videoTpl = fs.readFileSync(path.join(TEMPLATES_DIR, 'video.html'), 'utf8');
  const videoHtml = videoTpl
    .replaceAll('__VIDEO_TITLE__', escapeHtml(videoTitle))
    .replaceAll('__THEME_ID__', themeSpec.id)
    .replaceAll('__STYLE__', effectiveStyle)
    .replace('__TELEMETRY_JSON__', embeddedJson)
    .replace('__VIDEO_SPEC_JSON__', safeJsonForScriptTag(resolvedVideoSpec));

  fs.writeFileSync(path.join(outDir, 'index.html'), indexHtml, 'utf8');
  fs.writeFileSync(path.join(outDir, 'wrapped.html'), wrappedHtml, 'utf8');
  fs.writeFileSync(path.join(outDir, 'cards.html'), cardsHtml, 'utf8');
  fs.writeFileSync(path.join(outDir, 'video.html'), videoHtml, 'utf8');
  fs.writeFileSync(path.join(outDir, 'video_spec.json'), `${JSON.stringify(resolvedVideoSpec, null, 2)}\n`, 'utf8');
  fs.copyFileSync(path.join(TEMPLATES_DIR, 'styles.css'), path.join(outDir, 'styles.css'));
  fs.copyFileSync(path.join(TEMPLATES_DIR, 'app.js'), path.join(outDir, 'app.js'));

  const generatedFiles = ['index.html', 'styles.css', 'app.js', 'wrapped.html', 'cards.html', 'video.html', 'video_spec.json'];

  if (effectiveStyle === 'corporate') {
    const deckTpl = fs.readFileSync(path.join(TEMPLATES_DIR, 'corporate-deck.html'), 'utf8');
    const deckHtml = deckTpl
      .replaceAll('__DECK_TITLE__', escapeHtml(deckTitle))
      .replaceAll('__THEME_ID__', themeSpec.id)
      .replaceAll('__STYLE__', effectiveStyle)
      .replace('__THEME_CSS__', themeStyleTag)
      .replace('__TELEMETRY_JSON__', embeddedJson);
    fs.writeFileSync(path.join(outDir, 'corporate-deck.html'), deckHtml, 'utf8');
    generatedFiles.push('corporate-deck.html');
  }

  const hipster = detectHipster(env);

  return {
    outDir,
    style: effectiveStyle,
    audience: effectiveAudience,
    window_label: windowLabel,
    scope_profile: story.meta?.scope_profile || 'multi-repo-portfolio',
    quality_radar_status: story.quality_radar?.overall_status || 'HEALTHY',
    theme: themeSpec.id,
    branding: Boolean(branding),
    maestro_detected: maestroDetected,
    branding_label: branding ? brandingLabel : '',
    crew_url: branding ? crewUrl : null,
    maestro_url: branding ? maestroUrl : null,
    public_share_safe: publicShareSafe,
    hipster,
    video: {
      source: resolvedVideoSpec.source,
      seed: resolvedVideoSpec.seed,
      format: resolvedVideoSpec.format,
      width: resolvedVideoSpec.width,
      height: resolvedVideoSpec.height,
      fps: resolvedVideoSpec.fps,
      paletteId: resolvedVideoSpec.paletteId,
      backdrop: resolvedVideoSpec.backdrop?.type,
      choreography: resolvedVideoSpec.choreography?.id,
      totalDurationMs: resolvedVideoSpec.totalDurationMs,
    },
    files: generatedFiles,
    metrics_story_sha256: story.meta?.metrics_story_sha256 || '',
  };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname);
if (isMain) {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(err.message);
    process.exit(2);
  }
  if (opts.help || !opts.metrics || !opts.out) {
    console.log(
      `Usage: node engine/build_report.mjs --metrics <metrics_story.json> --out <dir> [--style ${OUTPUT_STYLES.join('|')}] [--audience executive|technical] [--theme ${Object.keys(CURATED_THEMES).join('|')}] [--theme-css <file.css>] [--images-dir <dir>] [--video-spec <file.json>] [--video-seed <seed|random>] [--video-format landscape|square|portrait|reels] [--video-fps 30] [--video-scene-sec 6.5] [--brand-maestro] [--no-branding] [--title "Title"]`
    );
    process.exit(opts.help ? 0 : 2);
  }
  const res = buildReport({
    metricsPath: opts.metrics,
    outDir: opts.out,
    style: opts.style,
    audience: opts.audience,
    theme: opts.theme,
    themeCssPath: opts.themeCss,
    photosDir: opts.photos,
    branding: opts.branding,
    brandMaestro: opts.brandMaestro,
    title: opts.title,
    videoSpecPath: opts.videoSpec,
    videoSeed: opts.videoSeed,
    videoFormat: opts.videoFormat,
    videoFps: opts.videoFps,
    videoSceneSec: opts.videoSceneSec,
  });
  console.log(JSON.stringify({ status: 'PASS', ...res }, null, 2));
}
