# Project Rules & Context

## Overview
- Mobile-friendly web sketch collector hosted on Cloudflare (static assets from `docs/`, live at `https://sketch-collector.cassieurry.workers.dev`; GitHub Pages was dropped because the account-wide `cassieurry.me` custom domain hijacks project URLs — never change that domain's settings), backed by Supabase (Storage bucket + Postgres table), paired with a Google Colab PyTorch machine learning project for an Intro to Machine Learning final project.
- Primary expected input: finger on a phone browser (also supports desktop/pointer input).
- **Scope for Claude:** build only the web app and Supabase setup (data collection). The student writes the PyTorch / Colab half themselves — do not write notebook or model code.
- Collection target: ~300–500 sketches from ~20+ different people.

## Folder Layout
```
docs/                 # Cloudflare static-assets directory (no build command; auto-deploys on push to main)
  index.html
  styles.css
  app.js
supabase/
  schema.sql          # run once in the Supabase SQL Editor
scripts/
  backup.py           # stdlib-only backup: table → CSV/JSON, bucket → PNGs (needs SUPABASE_SECRET_KEY)
backup/               # backup output; gitignored (contains friends' drawings)
```

## Exact Sketch Classes (`class_label`)
Use these exact 10 strings everywhere (UI prompts, paths, DB constraints). This list is also the **fixed prompt order** every artist follows:
1. `key`
2. `cat`
3. `t_shirt`
4. `crown`
5. `camera`
6. `guitar`
7. `clock`
8. `flower`
9. `envelope`
10. `house`

## Collection Flow
- Artist types a nickname → normalized to `artist_id` (lowercase, `[a-z0-9_]`, 2–24 chars) and remembered on the device.
- One **round** = drawing all 10 classes in the fixed order above. Round 1 is the main ask; after it, the artist may optionally do more rounds.
- Hard cap: **5 drawings per class per user** (so at most 5 rounds), enforced in Postgres.

## Supabase Storage & Postgres Schema
- **Project URL:** `https://koojhbsgfywwmghqvanw.supabase.co`
- **Auth:** Supabase **anonymous sign-in** (enabled in the dashboard). Every browser gets a stable `auth.uid()`; used for RLS, the per-class cap, and safe orphan cleanup.
- **Storage bucket:** `sketches` (private, PNG only, ~200 KB file limit)
- **File path convention:** `{class_label}/{artist_id}_{drawing_id}.png`
- **Postgres table:** `drawings`
  - Columns: `id` (= `drawing_id`, client-generated UUID), `user_id` (anonymous auth uid, set server-side), `artist_id`, `class_label`, `image_path`, `app_version`, `created_at`
  - `artist_id` = who drew it (used for organizing and artist-disjoint splits); `user_id` = which signed-in browser sent it (security, caps, and detecting nickname collisions).
- **Security:** Insert-only RLS on `drawings` with `CHECK` constraints. Storage allows insert of correctly-named PNGs, plus select/delete of the user's *own* objects for 10 minutes (needed for orphan cleanup only). Do **not** add a managed passcode requirement.
- The publishable/anon key may appear in `app.js`. The `service_role` / secret key must **never** be committed or used in the web app.

## Strictly Excluded Fields & Features
Do **not** include:
- `device_type`
- `drawing_ms`
- Raw `(x, y, t)` stroke coordinate arrays
- Heavy drawing libraries (use plain HTML5 `<canvas>` + Pointer Events with a `destination-out` eraser)

## Canvas & Export Requirements
- Use plain HTML5 `<canvas>` and Pointer Events with `touch-action: none` so mobile scrolling/bouncing doesn't interfere with drawing.
- Include eraser (`destination-out`) and clear controls, plus prompt cycling across the 10 classes in the fixed order.
- Export drawings as `256x256` PNGs with a solid white (`#FFFFFF`) background and black (`#000000`) strokes.
- Two-step upload: upload PNG `Blob` to `sketches` bucket first (`upsert: false`), then insert metadata into `drawings`; if the DB insert fails after upload, delete the uploaded Storage file so no orphaned file remains.
- Load `@supabase/supabase-js` from a CDN at a pinned version (no build step).

## Downstream ML Experiments (student-owned, for context only)
The exported data must support:
1. Random split vs. artist-disjoint split (`artist_id` grouped)
2. Dataset size / sample-efficiency learning curve
3. Regularization, loss function, and optimizer tuning
4. Confusion matrix and error/misclassification analysis
5. Pretraining on Google Quick, Draw! (same 10 classes) then testing on crowd sketches

## Workflow & Code Style
- Build in small, reviewable steps: `supabase/schema.sql` first, then `docs/index.html`, `docs/styles.css`, and `docs/app.js`.
- Keep code clean, readable, and scoped to what was agreed. Do not invent extra database columns or features without asking.
