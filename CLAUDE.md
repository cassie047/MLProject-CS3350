# Project Rules & Context

## Overview
- Mobile-friendly web sketch collector hosted on GitHub Pages, backed by Supabase (Storage bucket + Postgres table), paired with a Google Colab PyTorch machine learning project for an Intro to Machine Learning final project.
- Primary expected input: finger on a phone browser (also supports desktop/pointer input).

## Exact Sketch Classes (`class_label`)
Use these exact 10 strings everywhere (UI prompts, paths, DB constraints, and Colab):
- `key`
- `cat`
- `t_shirt`
- `crown`
- `camera`
- `guitar`
- `clock`
- `flower`
- `envelope`
- `house`

## Supabase Storage & Postgres Schema (Option 1)
- **Storage bucket:** `sketches`
- **File path convention:** `{class_label}/{artist_id}_{drawing_id}.png`
- **Postgres table:** `drawings`
  - Columns: `id`, `artist_id`, `class_label`, `image_path`, `app_version`, `created_at`
- **Security:** Insert-only Row Level Security (RLS) with `CHECK` constraints (allowed `class_label` values, payload/path checks) and non-passcode anti-abuse guardrails. Do **not** add a managed passcode requirement.

## Strictly Excluded Fields & Features
Do **not** include:
- `device_type`
- `drawing_ms`
- Raw `(x, y, t)` stroke coordinate arrays
- Heavy drawing libraries (use plain HTML5 `<canvas>` + Pointer Events with a `destination-out` eraser)

## Canvas & Export Requirements
- Use plain HTML5 `<canvas>` and Pointer Events with `touch-action: none` so mobile scrolling/bouncing doesn't interfere with drawing.
- Include eraser (`destination-out`) and clear controls, plus prompt cycling across the 10 classes.
- Export drawings as `256x256` PNGs with a solid white (`#FFFFFF`) background and black (`#000000`) strokes.
- Two-step upload: upload PNG `Blob` to `sketches` bucket first, then insert metadata into `drawings`; if the DB insert fails after upload, delete the uploaded Storage file so no orphaned file remains.

## Google Colab PyTorch Experiments
Support loading exported `drawings` metadata + `sketches` PNGs into a PyTorch `Dataset` for these four experiments:
1. Random split vs. artist-disjoint split (`artist_id` grouped)
2. Dataset size / sample-efficiency learning curve
3. Regularization, loss function, and optimizer tuning
4. Confusion matrix and error/misclassification analysis

## Workflow & Code Style
- Build in small, reviewable steps (e.g., `supabase/schema.sql` first, then `index.html`, `styles.css`, and `app.js`, then the Colab notebook).
- Keep code clean, readable, and scoped to what was agreed. Do not invent extra database columns or features without asking.
EOF