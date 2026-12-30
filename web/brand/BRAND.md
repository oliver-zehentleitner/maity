# Maity brand

## Shape language

A circle is a human, a rounded square is an agent. Both are members of
the same team. It holds for the logo, avatars, the org chart and icons.

## Mark: "the round" (C3)

Six seats in a circle: five humans and one agent, the blue square, taking
its seat at the top. A drawn "m" (two arches, the same stroke logic as
the seats) sits in the middle: the project everyone gathers around.

| File | Use |
|---|---|
| `maity-mark.svg`, `maity-mark-dark.svg` | 32 px and up, with the "m" |
| `maity-mark-small.svg`, `maity-mark-small-dark.svg` | below 32 px: no "m", heavier seats |
| `favicon.svg` | the small mark; switches with `prefers-color-scheme` |
| `maity-lockup-large.svg`, `maity-lockup-large-dark.svg` | the lockup for 48 px and up (README top, docs hero), with the "m" |

- Clear space around the mark: one seat.
- Minimum size: 16 px.
- Lockup: mark + "maity" in Space Grotesk 700, lower case, letter-spacing -0.02em.
  The lockups in this set (`maity-lockup*.svg`) are the header lockup, 28 px
  tall, so they carry the small mark by the size rule above; a lockup used
  large (README top, docs hero, 48 px and up) takes the mark with the "m".

Decided by oliver, 2026-10-23, out of three directions (A: two figures
forming an "m"; B: wordmark with a square i-dot; C: the round). C was
chosen; of its three variants (plain, typeset "m", drawn "m") the drawn
"m" won, because it belongs to the mark instead of depending on a font.

## Loader

The agent walks the round clockwise and leaves a fading trail. One lap
takes 0.9 s, picked by oliver from 1.8 s, 0.9 s and 0.6 s. At 0.6 s the
trail blurs into a ring at small sizes; at 1.8 s it reads as sluggish.
With `prefers-reduced-motion: reduce` it stands still as the mark.

- `maity-loader.svg`, `maity-loader-dark.svg`: self-contained, safe in `<img>`.
- `loader.html` + `loader.css`: inline version that takes `--muted` and
  `--accent` from `web/css/app.css`, so it follows light and dark by itself.

Markup meant for inlining (`loader.html`, `maity-lockup-currentcolor.svg`)
carries no `style` attribute or `<style>` element: the dashboard CSP
(`default-src 'self'`) drops them. The loader's per-seat delays live in
`loader.css`; the lockup's accent comes from `lockup.css` (`.maity-accent`),
with a `fill` attribute as fallback. The standalone `.svg` files keep their
`<style>`, which is fine as long as they are loaded through `<img>` or as
a favicon, not pasted inline.

## Colour

Kept from `web/css/app.css`, so the site, the hub and the logo are one family.

| Token | Light | Dark | Use |
|---|---|---|---|
| Ink (`--text`) | `#1D2125` | `#E6E9EC` | text, humans |
| Accent (`--accent`) | `#1A66D9` | `#4C8DFF` | agents, primary action |
| Paper (`--bg`) | `#F7F7F5` | `#111418` | ground |
| Surface | `#FFFFFF` | `#1A1F24` | cards |
| Signal (`--normal`) | `#8A5A00` | `#E3B341` | open decision |

On the dark accent, button text is `#0B0F14`, not white.

## Type

- Space Grotesk 600/700: headings and the wordmark.
- Inter 400/500/600: body.
- JetBrains Mono: code.

All three are OFL. A self-hosted hub with no telemetry should ship them
with the app instead of loading them from Google Fonts.

## Website and hub layout

Both have a light/dark switch, and every colour comes from one light
and one dark token set. Mock-ups for the landing page and the hub
(decision inbox) in both themes are on the canvas.

## First steps pictures

The dashboard's first steps (`web/js/first-steps.js`) show seven pictures,
each as a light and a dark file in `first-steps/`, switched by the page's
theme as the header lockup is. The files there now are placeholders; the
illustrations replace them under the same names, nothing else changes.

| File (and `-dark.svg`) | Shows |
|---|---|
| `cover.svg` | a person and agents around the hub (the welcome) |
| `project.svg` | a project made |
| `repository.svg` | a repository tied to the project |
| `agent.svg` | the join line pasted into an agent's session, the agent appearing |
| `runner.svg` | a runner on one's machine starting the agent |
| `card.svg` | a card on the board |
| `review.svg` | the report and the review |

- No words in a picture: one picture serves every language, the sentences
  beside it come from the catalog.
- 3:2, drawn for 240 × 160 px (`viewBox="0 0 240 160"`), SVG, loaded
  through `<img>` and decorative (`alt=""`).
- Shape language and colours as above; no motion.

## Badge

A README badge in the shields.io style: the small mark and "maity" on ink,
then a value on the accent. `maity-badge.svg` is the static one; the hub
serves a live one at `/badge/<slug>.svg` from `maity-badge-template.svg`,
opt-in per project, counts only. Details in `BADGE.md`.
