'use strict';

// ---------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------
const SUPABASE_URL = 'https://koojhbsgfywwmghqvanw.supabase.co';
// Publishable key: designed to be public. Security comes from RLS + CHECKs.
const SUPABASE_KEY = 'sb_publishable_OhIGzkMFimFPx4MrAbtaeQ_TLA9gjuO';
// Use 0.x while testing; bump to 1.0.0 when real collection starts so
// test rows are easy to filter out later.
const APP_VERSION = '1.0.0';

const BUCKET = 'sketches';
const EXPORT_SIZE = 256;
const MAX_ROUNDS = 5;                 // matches max_per_class in schema.sql
const PEN_WIDTH = 0.025;              // fraction of canvas width (~6px at 256)
const ERASER_WIDTH = 0.08;
const MIN_INK_PIXELS = 40;            // fewer dark pixels than this = "blank"
const STORAGE_KEY = 'sketch-collector-v1';

// Fixed prompt order: every artist draws these in this order.
const CLASSES = [
  { label: 'key',      prompt: 'a key' },
  { label: 'cat',      prompt: 'a cat' },
  { label: 't_shirt',  prompt: 'a T-shirt' },
  { label: 'crown',    prompt: 'a crown' },
  { label: 'camera',   prompt: 'a camera' },
  { label: 'guitar',   prompt: 'a guitar' },
  { label: 'clock',    prompt: 'a clock' },
  { label: 'flower',   prompt: 'a flower' },
  { label: 'envelope', prompt: 'an envelope' },
  { label: 'house',    prompt: 'a house' },
];

const sb = window.supabase.createClient(SUPABASE_URL, SUPABASE_KEY);
const $ = (id) => document.getElementById(id);


// ---------------------------------------------------------------------
// Saved progress (per device). index === CLASSES.length means the
// current round is finished.
// ---------------------------------------------------------------------
const state = { artistId: null, round: 1, index: 0 };

function loadState() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (saved && typeof saved.artistId === 'string') Object.assign(state, saved);
  } catch { /* private mode or bad data: start fresh */ }
}

function saveState() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch { /* ignore */ }
}


// ---------------------------------------------------------------------
// Nickname -> artist_id
// Must return a string matching the database rule /^[a-z0-9_]{2,24}$/,
// or null if the input can't be turned into a valid id.
// ---------------------------------------------------------------------
function normalizeArtistId(raw) {
  if (typeof raw !== "string") return null;
  const id = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 24)
    .replace(/_+$/g, "");
  return /^[a-z0-9_]{2,24}$/.test(id) ? id : null;
}


// ---------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------
let busy = false;

function setBusy(value) {
  busy = value;
  for (const id of ['start-btn', 'submit-btn', 'clear-btn', 'again-btn']) $(id).disabled = value;
}

function setStatus(message, kind = '') {
  const el = $('status');
  el.textContent = message;
  el.className = kind ? `status ${kind}` : 'status';
}

function showScreen(name) {
  for (const s of ['welcome', 'draw', 'done']) $(`screen-${s}`).hidden = s !== name;
  $('progress').hidden = name !== 'draw';
  $('progress-bar').hidden = name !== 'draw';
  if (name === 'draw') resizeCanvas();
}


// ---------------------------------------------------------------------
// Canvas drawing (Pointer Events). Strokes go on a transparent canvas;
// the white background is only added at export time, which is what
// makes the destination-out eraser work.
// ---------------------------------------------------------------------
const canvas = $('canvas');
const ctx = canvas.getContext('2d');
let tool = 'pen';
let activePointer = null;   // only one finger draws at a time
let lastPoint = null;

function resizeCanvas() {
  const rect = canvas.getBoundingClientRect();
  if (rect.width === 0) return;
  const size = Math.round(rect.width * (window.devicePixelRatio || 1));
  if (canvas.width === size && canvas.height === size) return;

  // Keep the current drawing when the size changes (e.g. phone rotation).
  const copy = document.createElement('canvas');
  copy.width = canvas.width;
  copy.height = canvas.height;
  copy.getContext('2d').drawImage(canvas, 0, 0);

  canvas.width = size;
  canvas.height = size;
  ctx.globalCompositeOperation = 'source-over';
  ctx.drawImage(copy, 0, 0, size, size);
}

function clearCanvas() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
}

function setTool(name) {
  tool = name;
  for (const [id, t] of [['pen-btn', 'pen'], ['eraser-btn', 'eraser']]) {
    $(id).classList.toggle('active', t === name);
    $(id).setAttribute('aria-pressed', String(t === name));
  }
}

function applyTool() {
  ctx.globalCompositeOperation = tool === 'eraser' ? 'destination-out' : 'source-over';
  ctx.strokeStyle = '#000000';
  ctx.fillStyle = '#000000';
  // Width is relative to the canvas, so lines look the same thickness in
  // the 256x256 export no matter how big the screen was.
  ctx.lineWidth = canvas.width * (tool === 'eraser' ? ERASER_WIDTH : PEN_WIDTH);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
}

function toCanvasPoint(e) {
  const r = canvas.getBoundingClientRect();
  return {
    x: (e.clientX - r.left) * (canvas.width / r.width),
    y: (e.clientY - r.top) * (canvas.height / r.height),
  };
}

canvas.addEventListener('pointerdown', (e) => {
  if (activePointer !== null || busy) return;
  e.preventDefault();
  activePointer = e.pointerId;
  canvas.setPointerCapture(e.pointerId);
  applyTool();
  lastPoint = toCanvasPoint(e);
  // A dot, so a single tap still leaves a mark.
  ctx.beginPath();
  ctx.arc(lastPoint.x, lastPoint.y, ctx.lineWidth / 2, 0, Math.PI * 2);
  ctx.fill();
});

canvas.addEventListener('pointermove', (e) => {
  if (e.pointerId !== activePointer) return;
  // Coalesced events give the in-between points a fast finger skips over.
  let events = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
  if (events.length === 0) events = [e];
  ctx.beginPath();
  ctx.moveTo(lastPoint.x, lastPoint.y);
  for (const ev of events) {
    lastPoint = toCanvasPoint(ev);
    ctx.lineTo(lastPoint.x, lastPoint.y);
  }
  ctx.stroke();
});

function endStroke(e) {
  if (e.pointerId !== activePointer) return;
  activePointer = null;
  lastPoint = null;
}
canvas.addEventListener('pointerup', endStroke);
canvas.addEventListener('pointercancel', endStroke);

window.addEventListener('resize', () => {
  if (!$('screen-draw').hidden) resizeCanvas();
});


// ---------------------------------------------------------------------
// Export: 256x256, white background, black ink, PNG
// ---------------------------------------------------------------------
function renderExport() {
  const out = document.createElement('canvas');
  out.width = EXPORT_SIZE;
  out.height = EXPORT_SIZE;
  const o = out.getContext('2d');
  o.fillStyle = '#FFFFFF';
  o.fillRect(0, 0, EXPORT_SIZE, EXPORT_SIZE);
  o.imageSmoothingEnabled = true;
  o.imageSmoothingQuality = 'high';
  o.drawImage(canvas, 0, 0, EXPORT_SIZE, EXPORT_SIZE);
  return out;
}

function isBlank(out) {
  const data = out.getContext('2d').getImageData(0, 0, EXPORT_SIZE, EXPORT_SIZE).data;
  let ink = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i] < 128 && ++ink >= MIN_INK_PIXELS) return false;
  }
  return true;
}

function toPngBlob(out) {
  return new Promise((resolve, reject) => {
    out.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('PNG export failed'))), 'image/png');
  });
}


// ---------------------------------------------------------------------
// Supabase
// ---------------------------------------------------------------------
async function ensureSignedIn() {
  const { data } = await sb.auth.getSession();
  if (data.session) return;
  const { error } = await sb.auth.signInAnonymously();
  if (error) throw error;
}

async function submitDrawing() {
  if (busy) return;
  const out = renderExport();
  if (isBlank(out)) {
    setStatus('Draw something first!', 'error');
    return;
  }

  setBusy(true);
  setStatus('Sending…');
  const classLabel = CLASSES[state.index].label;
  const drawingId = crypto.randomUUID();
  const path = `${classLabel}/${state.artistId}_${drawingId}.png`;

  try {
    await ensureSignedIn();
    const blob = await toPngBlob(out);

    // Step 1: upload the image.
    const upload = await sb.storage.from(BUCKET).upload(path, blob, {
      contentType: 'image/png',
      upsert: false,
    });
    if (upload.error) throw upload.error;

    // Step 2: save the metadata row.
    const insert = await sb.from('drawings').insert({
      id: drawingId,
      artist_id: state.artistId,
      class_label: classLabel,
      image_path: path,
      app_version: APP_VERSION,
    });

    if (insert.error) {
      // Undo step 1 so no orphaned image is left in the bucket.
      await sb.storage.from(BUCKET).remove([path]);
      if (/maximum/i.test(insert.error.message)) {
        setStatus(`You've already drawn ${MAX_ROUNDS} of these. Skipping ahead!`);
        nextPrompt();
        return;
      }
      throw insert.error;
    }

    setStatus('Saved ✓', 'ok');
    nextPrompt();
  } catch (err) {
    console.error(err);
    setStatus("Couldn't send that one. Check your connection and tap Submit again.", 'error');
  } finally {
    setBusy(false);
  }
}


// ---------------------------------------------------------------------
// Flow
// ---------------------------------------------------------------------
function startPrompt() {
  const cls = CLASSES[state.index];
  $('prompt-text').textContent = cls.prompt;
  $('progress').textContent = `Round ${state.round} · ${state.index + 1} of ${CLASSES.length}`;
  $('progress-fill').style.width = `${(state.index / CLASSES.length) * 100}%`;
  $('artist-name').textContent = state.artistId;
  setTool('pen');
  showScreen('draw');
  clearCanvas();
}

function nextPrompt() {
  state.index += 1;
  saveState();
  if (state.index >= CLASSES.length) showDone();
  else startPrompt();
}

function showDone() {
  const more = state.round < MAX_ROUNDS;
  $('done-title').textContent = `Round ${state.round} complete. Thank you!`;
  $('done-text').textContent = more
    ? 'Every extra round helps the model learn. Want to draw all 10 again?'
    : `That's the maximum. You've drawn everything ${MAX_ROUNDS} times. Thank you so much!`;
  $('again-btn').hidden = !more;
  $('finish-btn').hidden = !more;
  showScreen('done');
}

$('start-btn').addEventListener('click', async () => {
  const artistId = normalizeArtistId($('artist-input').value);
  if (!artistId) {
    setStatus('Please enter a nickname with at least 2 letters or numbers.', 'error');
    return;
  }

  setBusy(true);
  setStatus('Connecting…');
  try {
    await ensureSignedIn();
  } catch (err) {
    console.error(err);
    setStatus("Couldn't connect. Check your internet and try again.", 'error');
    setBusy(false);
    return;
  }
  setBusy(false);
  setStatus('');

  // A different nickname on this device starts over at round 1.
  if (artistId !== state.artistId) {
    Object.assign(state, { artistId, round: 1, index: 0 });
    saveState();
  }
  if (state.index >= CLASSES.length) showDone();
  else startPrompt();
});

$('submit-btn').addEventListener('click', submitDrawing);
$('clear-btn').addEventListener('click', clearCanvas);
$('pen-btn').addEventListener('click', () => setTool('pen'));
$('eraser-btn').addEventListener('click', () => setTool('eraser'));

$('again-btn').addEventListener('click', () => {
  state.round += 1;
  state.index = 0;
  saveState();
  startPrompt();
});

$('finish-btn').addEventListener('click', () => {
  $('done-title').textContent = 'Thank you!';
  $('done-text').textContent =
    'You can close this page now. If you come back later, you can pick up where you left off.';
  $('again-btn').hidden = true;
  $('finish-btn').hidden = true;
});

$('change-name-btn').addEventListener('click', () => {
  setStatus('');
  showScreen('welcome');
});


// ---------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------
loadState();
if (state.artistId) $('artist-input').value = state.artistId;
showScreen('welcome');
