/* North Pole Labs — Holiday Snowglobe, Sleigh Run & Nakaya Snowflake Lab
 * Built collaboratively by the Staff team (zero external dependencies, strict CSP safe).
 */
(function () {
  'use strict';

  var canvas = document.getElementById('holiday-canvas');
  if (!canvas) return;
  var ctx = canvas.getContext('2d');
  if (!ctx) return;

  var REDUCED_MOTION = Boolean(
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );

  // --- Shared Staff Team Data (from the Christmas Break Jam) ---
  var COMBO_CALLOUTS = [
    'Flue-in-One!',
    'Tinsel Trickshot!',
    'Stocking Stuffer Streak!',
    'Soot-Free Snipe!',
    'Rooftop Ricochet!'
  ];

  var NAKAYA_REGIMES = [
    {
      id: 'thin-plates',
      name: 'Thin Plates',
      temp: -2,
      sat: 0.25,
      range: '0 to -3 C · Low supersaturation',
      desc: 'Flat, unbranched hexagonal plates with mirror-smooth basal facets.'
    },
    {
      id: 'needles',
      name: 'Needles',
      temp: -5,
      sat: 0.85,
      range: '-4 to -6 C · High supersaturation',
      desc: 'Slender c-axis ice rods with delicate hollow tips.'
    },
    {
      id: 'hollow-columns',
      name: 'Hollow Columns',
      temp: -8,
      sat: 0.50,
      range: '-6 to -10 C · Moderate supersaturation',
      desc: 'Hexagonal prisms with hourglass end cavities.'
    },
    {
      id: 'sector-plates',
      name: 'Sector Plates',
      temp: -14,
      sat: 0.48,
      range: '-10 to -20 C · Moderate supersaturation',
      desc: 'Broad six-lobed ridged plates with crystalline vein lines.'
    },
    {
      id: 'stellar-dendrites',
      name: 'Stellar Dendrites',
      temp: -15,
      sat: 0.90,
      range: '-12 to -16 C · High supersaturation',
      desc: 'Lacy six-armed branching stars — the classic holiday snowflake.'
    }
  ];

  var NOTE_FREQ = {
    E4: 329.63, F4: 349.23, G4: 392.00, A4: 440.00, B4: 493.88,
    C5: 523.25, D5: 587.33, E5: 659.25, F5: 698.46, G5: 783.99,
    A5: 880.00, B5: 987.77, C6: 1046.50
  };

  var MELODIES = {
    jingle: {
      bpm: 130,
      notes: [
        ['E5', 1], ['E5', 1], ['E5', 2],
        ['E5', 1], ['E5', 1], ['E5', 2],
        ['E5', 1], ['G5', 1], ['C5', 1.5], ['D5', 0.5], ['E5', 4],
        ['F5', 1], ['F5', 1], ['F5', 1.5], ['F5', 0.5],
        ['F5', 1], ['E5', 1], ['E5', 1], ['E5', 0.5], ['E5', 0.5],
        ['E5', 1], ['D5', 1], ['D5', 1], ['E5', 1], ['D5', 2], ['G5', 2]
      ]
    },
    silent: {
      bpm: 84,
      notes: [
        ['G4', 1.5], ['A4', 0.5], ['G4', 1], ['E4', 3],
        ['G4', 1.5], ['A4', 0.5], ['G4', 1], ['E4', 3],
        ['D5', 2], ['D5', 1], ['B4', 3],
        ['C5', 2], ['C5', 1], ['G4', 3],
        ['A4', 2], ['A4', 1], ['C5', 1.5], ['B4', 0.5], ['A4', 1],
        ['G4', 1.5], ['A4', 0.5], ['G4', 1], ['E4', 3]
      ]
    },
    chimes: {
      bpm: 96,
      notes: [
        ['C5', 1], ['E5', 1], ['G5', 2], ['B5', 1], ['G5', 1], ['E5', 2],
        ['D5', 1], ['F5', 1], ['A5', 2], ['G5', 2], ['C6', 2]
      ]
    }
  };

  // --- Web Audio Celesta & Sound Effects Engine (AI Infrastructure guardrails) ---
  var audioCtx = null;
  var musicOn = false;
  var activeTune = 'jingle';
  var musicTimer = null;
  var musicStep = 0;

  function ensureAudio() {
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    if (!audioCtx) {
      audioCtx = new AC();
    }
    if (audioCtx.state === 'suspended') {
      audioCtx.resume().catch(function () {});
    }
    return audioCtx;
  }

  function playBell(freq, duration, volume, delaySec) {
    var ac = ensureAudio();
    if (!ac || document.hidden) return;
    var now = ac.currentTime + (delaySec || 0);
    var dur = Math.max(0.12, duration || 0.7);
    var vol = Math.min(0.22, volume || 0.09);

    var master = ac.createGain();
    master.gain.setValueAtTime(0.0001, now);
    master.gain.linearRampToValueAtTime(vol, now + 0.012);
    master.gain.exponentialRampToValueAtTime(0.0001, now + dur);
    master.connect(ac.destination);

    var osc1 = ac.createOscillator();
    osc1.type = 'sine';
    osc1.frequency.setValueAtTime(freq, now);
    osc1.connect(master);

    var osc2 = ac.createOscillator();
    osc2.type = 'triangle';
    osc2.frequency.setValueAtTime(freq * 2, now);
    var g2 = ac.createGain();
    g2.gain.setValueAtTime(0.24, now);
    g2.gain.exponentialRampToValueAtTime(0.001, now + dur * 0.55);
    osc2.connect(g2);
    g2.connect(master);

    osc1.start(now);
    osc2.start(now);
    osc1.stop(now + dur + 0.03);
    osc2.stop(now + dur + 0.03);
  }

  function playWhoosh(pitch) {
    if (!musicOn) return;
    playBell(pitch || 440, 0.22, 0.05, 0);
  }

  function playComboChord(streak) {
    if (!musicOn) return;
    var base = [523.25, 659.25, 783.99, 987.77, 1046.5];
    var idx = Math.min(base.length - 1, Math.max(0, streak - 1));
    playBell(base[idx], 0.45, 0.09, 0);
    playBell(base[idx] * 1.25, 0.5, 0.07, 0.06);
  }

  function stopMusicLoop() {
    if (musicTimer !== null) {
      clearTimeout(musicTimer);
      musicTimer = null;
    }
  }

  function stepMusicBox() {
    stopMusicLoop();
    if (!musicOn || document.hidden) return;
    var tune = MELODIES[activeTune] || MELODIES.jingle;
    var pair = tune.notes[musicStep % tune.notes.length];
    var freq = NOTE_FREQ[pair[0]] || 523.25;
    var beats = pair[1] || 1;
    var beatSec = 60 / tune.bpm;
    playBell(freq, Math.min(1.6, beats * beatSec * 1.45), 0.07, 0.02);
    // Highlight matching chime key if present
    highlightChimeKey(pair[0]);
    musicStep = (musicStep + 1) % tune.notes.length;
    musicTimer = setTimeout(stepMusicBox, Math.max(120, Math.round(beats * beatSec * 1000)));
  }

  function setMusicEnabled(enabled) {
    musicOn = Boolean(enabled);
    var btn = document.getElementById('music-toggle-btn');
    if (btn) {
      btn.classList.toggle('is-on', musicOn);
      btn.textContent = musicOn ? 'Music Box: On' : 'Music Box: Off';
      btn.setAttribute('aria-pressed', musicOn ? 'true' : 'false');
    }
    if (musicOn) {
      ensureAudio();
      musicStep = 0;
      stepMusicBox();
    } else {
      stopMusicLoop();
    }
  }

  // --- UI References ---
  var stageWrap = document.getElementById('stage-wrap');
  var teamView = document.getElementById('team-card-view');
  var hudEl = document.getElementById('stage-hud');
  var overlayEl = document.getElementById('sleigh-overlay');
  var overlayTitle = document.getElementById('overlay-title');
  var overlayBody = document.getElementById('overlay-body');
  var overlayStartBtn = document.getElementById('overlay-start-btn');
  var toolbarGlobe = document.getElementById('toolbar-globe');
  var toolbarSleigh = document.getElementById('toolbar-sleigh');
  var toolbarLab = document.getElementById('toolbar-lab');
  var mobileSleighControls = document.getElementById('mobile-sleigh-controls');

  var sideGlobe = document.getElementById('side-globe');
  var sideSleigh = document.getElementById('side-sleigh');
  var sideLab = document.getElementById('side-lab');

  var mode = 'globe';
  var W = 800;
  var H = 550;
  var DPR = 1;

  function resizeCanvas() {
    if (!stageWrap) return;
    var rect = stageWrap.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    DPR = Math.min(2, window.devicePixelRatio || 1);
    W = Math.round(rect.width);
    H = Math.round(rect.height);
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
  }

  // --- Helper PRNG for deterministic snowflake crystals ---
  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // --- Mode 1: Cozy Interactive Snowglobe ---
  var globe = {
    wind: 0.25,
    aurora: 0.78,
    fireplace: 0.85,
    shakeMag: 0,
    shakePhase: 0,
    pointerDown: false,
    pointerX: 0,
    pointerY: 0,
    prevX: 0,
    prevY: 0,
    flakes: [],
    sparks: [],
    smoke: [],
    stars: [],
    customCrystals: [],
    lightsTwinkle: 0
  };

  function initGlobePool() {
    globe.flakes = [];
    var count = REDUCED_MOTION ? 90 : 260;
    for (var i = 0; i < count; i++) {
      globe.flakes.push({
        x: Math.random(),
        y: Math.random(),
        vx: (Math.random() - 0.5) * 0.03,
        vy: 0.035 + Math.random() * 0.075,
        r: 1.1 + Math.random() * 2.5,
        alpha: 0.4 + Math.random() * 0.55,
        phase: Math.random() * Math.PI * 2,
        custom: null
      });
    }
    globe.stars = [];
    for (var s = 0; s < 56; s++) {
      globe.stars.push({
        x: Math.random(),
        y: Math.random() * 0.55,
        r: 0.7 + Math.random() * 1.4,
        tw: Math.random() * Math.PI * 2
      });
    }
    globe.smoke = [];
    for (var sm = 0; sm < 16; sm++) {
      globe.smoke.push({
        age: Math.random(),
        drift: (Math.random() - 0.5) * 0.3
      });
    }
  }

  function getGlobeGeometry() {
    var r = Math.min(W * 0.42, H * 0.43);
    var cx = W * 0.5;
    var cy = H * 0.46;
    return { cx: cx, cy: cy, r: r };
  }

  function spawnFairySparks(px, py, count, color) {
    var n = REDUCED_MOTION ? Math.min(8, count) : count;
    for (var i = 0; i < n; i++) {
      if (globe.sparks.length > 140) globe.sparks.shift();
      var ang = Math.random() * Math.PI * 2;
      var spd = 25 + Math.random() * 95;
      globe.sparks.push({
        x: px,
        y: py,
        vx: Math.cos(ang) * spd,
        vy: Math.sin(ang) * spd - 18,
        life: 1,
        r: 1.5 + Math.random() * 2.3,
        color: color || (Math.random() < 0.5 ? '#f6c945' : '#7ef5ce')
      });
    }
  }

  function shakeSnowglobe() {
    globe.shakeMag = REDUCED_MOTION ? 4 : 18;
    globe.shakePhase = 0;
    for (var i = 0; i < globe.flakes.length; i++) {
      var f = globe.flakes[i];
      var ang = Math.random() * Math.PI * 2;
      var spd = 0.25 + Math.random() * 0.55;
      f.vx += Math.cos(ang) * spd;
      f.vy += Math.sin(ang) * spd - 0.3;
    }
    var g = getGlobeGeometry();
    spawnFairySparks(g.cx, g.cy, 24, '#f6c945');
    if (musicOn) {
      playBell(783.99, 0.4, 0.08, 0);
      playBell(1046.5, 0.5, 0.07, 0.07);
    }
  }

  function updateGlobe(dt, t) {
    globe.lightsTwinkle = t;
    if (globe.shakeMag > 0.05) {
      globe.shakePhase += dt * 36;
      globe.shakeMag *= Math.pow(0.08, dt);
    } else {
      globe.shakeMag = 0;
    }

    var g = getGlobeGeometry();
    for (var i = 0; i < globe.flakes.length; i++) {
      var f = globe.flakes[i];
      var sway = Math.sin(t * 1.4 + f.phase) * 0.025;
      f.vx += (globe.wind * 0.14 + sway - f.vx) * Math.min(1, dt * 1.8);
      var targetVy = f.custom ? 0.045 : (0.04 + f.r * 0.018);
      f.vy += (targetVy - f.vy) * Math.min(1, dt * 1.6);

      if (globe.pointerDown) {
        var fx = g.cx + (f.x - 0.5) * g.r * 2;
        var fy = g.cy + (f.y - 0.5) * g.r * 2;
        var dx = fx - globe.pointerX;
        var dy = fy - globe.pointerY;
        var dist = Math.hypot(dx, dy);
        if (dist > 4 && dist < g.r * 0.55) {
          var force = (1 - dist / (g.r * 0.55)) * 1.9 * dt;
          f.vx += (-dy / dist) * force + (globe.pointerX - globe.prevX) * 0.0025;
          f.vy += (dx / dist) * force + (globe.pointerY - globe.prevY) * 0.0025;
        }
      }

      f.x += f.vx * dt;
      f.y += f.vy * dt;
      if (f.y > 1.03) {
        f.y = -0.02;
        f.x = Math.random();
      }
      if (f.y < -0.05) f.y = 0.02;
      if (f.x > 1.04) f.x = -0.03;
      if (f.x < -0.04) f.x = 1.03;
    }

    for (var sm = 0; sm < globe.smoke.length; sm++) {
      globe.smoke[sm].age += dt * 0.24;
      if (globe.smoke[sm].age > 1) globe.smoke[sm].age -= 1;
    }

    for (var sp = globe.sparks.length - 1; sp >= 0; sp--) {
      var p = globe.sparks[sp];
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.vy += 45 * dt;
      p.life -= dt * 1.35;
      if (p.life <= 0) globe.sparks.splice(sp, 1);
    }

    globe.prevX = globe.pointerX;
    globe.prevY = globe.pointerY;
  }

  function drawPineTree(x, y, h, color) {
    ctx.fillStyle = color;
    for (var tier = 0; tier < 3; tier++) {
      var topY = y - h + tier * (h * 0.24);
      var botY = y - h * (0.45 - tier * 0.22);
      var halfW = h * (0.20 + tier * 0.09);
      ctx.beginPath();
      ctx.moveTo(x, topY);
      ctx.lineTo(x - halfW, botY);
      ctx.lineTo(x + halfW, botY);
      ctx.closePath();
      ctx.fill();
    }
    // Snow cap
    ctx.fillStyle = 'rgba(235, 246, 255, 0.85)';
    ctx.beginPath();
    ctx.moveTo(x, y - h);
    ctx.lineTo(x - h * 0.12, y - h * 0.78);
    ctx.lineTo(x + h * 0.12, y - h * 0.78);
    ctx.closePath();
    ctx.fill();
  }

  function drawAurora(cx, topY, spanW, bandH, intensity, t) {
    if (intensity <= 0.02) return;
    ctx.save();
    for (var b = 0; b < 3; b++) {
      var grad = ctx.createLinearGradient(cx - spanW * 0.5, topY, cx + spanW * 0.5, topY + bandH);
      var a1 = (0.15 + b * 0.05) * intensity;
      grad.addColorStop(0, 'rgba(75, 227, 176, 0)');
      grad.addColorStop(0.35, 'rgba(75, 227, 176, ' + a1.toFixed(3) + ')');
      grad.addColorStop(0.65, 'rgba(106, 168, 255, ' + (a1 * 0.9).toFixed(3) + ')');
      grad.addColorStop(1, 'rgba(155, 118, 255, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      var base = topY + b * (bandH * 0.28);
      ctx.moveTo(cx - spanW * 0.55, base);
      for (var sx = -5; sx <= 5; sx++) {
        var px = cx + (sx / 5) * spanW * 0.55;
        var wave = Math.sin(t * (0.55 + b * 0.18) + sx * 0.75 + b * 1.4) * (14 + b * 5);
        ctx.lineTo(px, base + wave);
      }
      ctx.lineTo(cx + spanW * 0.55, base + bandH * 0.65);
      ctx.lineTo(cx - spanW * 0.55, base + bandH * 0.65);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  function renderGlobe(t) {
    // Rich backdrop behind globe
    var bg = ctx.createRadialGradient(W * 0.5, H * 0.42, 30, W * 0.5, H * 0.5, Math.max(W, H) * 0.7);
    bg.addColorStop(0, '#132a4f');
    bg.addColorStop(0.6, '#09162b');
    bg.addColorStop(1, '#040a16');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    var g = getGlobeGeometry();
    var offX = Math.sin(globe.shakePhase) * globe.shakeMag;
    var offY = Math.cos(globe.shakePhase * 1.3) * globe.shakeMag * 0.35;
    var cx = g.cx + offX;
    var cy = g.cy + offY;
    var r = g.r;

    // Soft halo behind glass sphere
    var halo = ctx.createRadialGradient(cx, cy, r * 0.72, cx, cy, r * 1.24);
    halo.addColorStop(0, 'rgba(106, 168, 255, 0.18)');
    halo.addColorStop(1, 'rgba(106, 168, 255, 0)');
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 1.24, 0, Math.PI * 2);
    ctx.fill();

    // Clip to glass sphere interior
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.clip();

    // Night sky inside globe
    var sky = ctx.createLinearGradient(cx, cy - r, cx, cy + r);
    sky.addColorStop(0, '#07142b');
    sky.addColorStop(0.55, '#122b52');
    sky.addColorStop(1, '#1e3e69');
    ctx.fillStyle = sky;
    ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

    // Stars
    for (var s = 0; s < globe.stars.length; s++) {
      var st = globe.stars[s];
      var sx = cx + (st.x - 0.5) * r * 1.9;
      var sy = cy - r + st.y * r * 1.65;
      var alpha = 0.45 + 0.45 * Math.sin(t * 2.1 + st.tw);
      ctx.fillStyle = 'rgba(245, 250, 255, ' + alpha.toFixed(3) + ')';
      ctx.beginPath();
      ctx.arc(sx, sy, st.r, 0, Math.PI * 2);
      ctx.fill();
    }

    // Crescent moon
    ctx.save();
    ctx.fillStyle = '#fff3c4';
    ctx.beginPath();
    ctx.arc(cx + r * 0.45, cy - r * 0.48, r * 0.11, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#0c1f3d';
    ctx.beginPath();
    ctx.arc(cx + r * 0.49, cy - r * 0.51, r * 0.10, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Aurora Borealis
    drawAurora(cx, cy - r * 0.72, r * 2.1, r * 0.55, globe.aurora, t);

    // Distant snow ridge
    ctx.fillStyle = '#213f66';
    ctx.beginPath();
    ctx.moveTo(cx - r, cy + r * 0.35);
    ctx.quadraticCurveTo(cx - r * 0.35, cy + r * 0.05, cx + r * 0.12, cy + r * 0.25);
    ctx.quadraticCurveTo(cx + r * 0.62, cy + r * 0.02, cx + r, cy + r * 0.30);
    ctx.lineTo(cx + r, cy + r);
    ctx.lineTo(cx - r, cy + r);
    ctx.closePath();
    ctx.fill();

    // Snow hill foreground
    var snowGrad = ctx.createLinearGradient(cx, cy + r * 0.22, cx, cy + r);
    snowGrad.addColorStop(0, '#e3f0ff');
    snowGrad.addColorStop(0.55, '#c2d8f2');
    snowGrad.addColorStop(1, '#8fb0d8');
    ctx.fillStyle = snowGrad;
    ctx.beginPath();
    ctx.moveTo(cx - r, cy + r * 0.42);
    ctx.quadraticCurveTo(cx - r * 0.15, cy + r * 0.24, cx + r * 0.35, cy + r * 0.38);
    ctx.quadraticCurveTo(cx + r * 0.75, cy + r * 0.48, cx + r, cy + r * 0.38);
    ctx.lineTo(cx + r, cy + r);
    ctx.lineTo(cx - r, cy + r);
    ctx.closePath();
    ctx.fill();

    // Pine trees
    drawPineTree(cx - r * 0.56, cy + r * 0.48, r * 0.42, '#143c3b');
    drawPineTree(cx - r * 0.38, cy + r * 0.44, r * 0.34, '#1b4f4a');
    drawPineTree(cx + r * 0.46, cy + r * 0.47, r * 0.44, '#143c3b');
    drawPineTree(cx + r * 0.63, cy + r * 0.52, r * 0.32, '#1f5a52');

    // Cozy Michigan Cabin
    var cabW = r * 0.48;
    var cabH = r * 0.28;
    var cabX = cx - cabW * 0.52;
    var cabY = cy + r * 0.46 - cabH;

    // Chimney + curling smoke
    var chimX = cabX + cabW * 0.72;
    var chimY = cabY - r * 0.16;
    for (var sm = 0; sm < globe.smoke.length; sm++) {
      var p = globe.smoke[sm];
      var sAge = p.age;
      var sx2 = chimX + r * 0.04 + (globe.wind * 75 + p.drift * 18) * sAge;
      var sy2 = chimY - sAge * r * 0.48;
      var sr = 4 + sAge * 13;
      ctx.fillStyle = 'rgba(220, 234, 252, ' + ((1 - sAge) * 0.26).toFixed(3) + ')';
      ctx.beginPath();
      ctx.arc(sx2, sy2, sr, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = '#5c3b36';
    ctx.fillRect(chimX, chimY, r * 0.085, r * 0.18);

    // Cabin walls
    ctx.fillStyle = '#5a3929';
    ctx.fillRect(cabX, cabY, cabW, cabH);
    ctx.strokeStyle = 'rgba(35, 20, 14, 0.55)';
    ctx.lineWidth = 1.5;
    for (var log = 1; log < 5; log++) {
      var ly = cabY + (cabH * log) / 5;
      ctx.beginPath();
      ctx.moveTo(cabX, ly);
      ctx.lineTo(cabX + cabW, ly);
      ctx.stroke();
    }

    // Cabin roof + thick snow overhang
    ctx.fillStyle = '#3a241b';
    ctx.beginPath();
    ctx.moveTo(cabX - cabW * 0.12, cabY + 4);
    ctx.lineTo(cabX + cabW * 0.5, cabY - r * 0.20);
    ctx.lineTo(cabX + cabW * 1.12, cabY + 4);
    ctx.closePath();
    ctx.fill();

    ctx.strokeStyle = '#edf6ff';
    ctx.lineWidth = Math.max(4, r * 0.032);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    ctx.moveTo(cabX - cabW * 0.10, cabY + 2);
    ctx.lineTo(cabX + cabW * 0.5, cabY - r * 0.20);
    ctx.lineTo(cabX + cabW * 1.10, cabY + 2);
    ctx.stroke();

    // Warm glowing cabin windows & snow bounce
    var flicker = 0.88 + 0.12 * Math.sin(t * 7.2) * Math.cos(t * 4.3);
    var glowAlpha = globe.fireplace * flicker;
    var winGlow = ctx.createRadialGradient(
      cabX + cabW * 0.5, cabY + cabH * 0.58, 4,
      cabX + cabW * 0.5, cabY + cabH * 0.72, cabW * 0.9
    );
    winGlow.addColorStop(0, 'rgba(255, 198, 92, ' + (0.42 * glowAlpha).toFixed(3) + ')');
    winGlow.addColorStop(1, 'rgba(255, 170, 60, 0)');
    ctx.fillStyle = winGlow;
    ctx.fillRect(cabX - cabW * 0.4, cabY, cabW * 1.8, cabH * 1.8);

    // Door & two warm windows
    ctx.fillStyle = '#3c2419';
    ctx.fillRect(cabX + cabW * 0.42, cabY + cabH * 0.42, cabW * 0.16, cabH * 0.58);
    var wColor = 'rgba(255, 214, 118, ' + (0.35 + 0.65 * glowAlpha).toFixed(3) + ')';
    ctx.fillStyle = wColor;
    var winW = cabW * 0.20;
    var winH = cabH * 0.36;
    ctx.fillRect(cabX + cabW * 0.12, cabY + cabH * 0.34, winW, winH);
    ctx.fillRect(cabX + cabW * 0.68, cabY + cabH * 0.34, winW, winH);
    // Window mullions
    ctx.strokeStyle = '#4f3021';
    ctx.lineWidth = 1.6;
    [0.12, 0.68].forEach(function (frac) {
      var wx = cabX + cabW * frac;
      var wy = cabY + cabH * 0.34;
      ctx.strokeRect(wx, wy, winW, winH);
      ctx.beginPath();
      ctx.moveTo(wx + winW * 0.5, wy);
      ctx.lineTo(wx + winW * 0.5, wy + winH);
      ctx.moveTo(wx, wy + winH * 0.5);
      ctx.lineTo(wx + winW, wy + winH * 0.5);
      ctx.stroke();
    });

    // Roofline holiday string lights
    var bulbColors = ['#ff6b7b', '#ffd166', '#4be3b0', '#70b5ff'];
    for (var bi = 0; bi < 9; bi++) {
      var bf = bi / 8;
      var bx = cabX - cabW * 0.08 + bf * cabW * 1.16;
      var by = cabY + 5 + Math.sin(bf * Math.PI) * 3;
      var pulse = 0.65 + 0.35 * Math.sin(t * 3.5 + bi * 1.1);
      ctx.fillStyle = bulbColors[bi % bulbColors.length];
      ctx.globalAlpha = pulse;
      ctx.beginPath();
      ctx.arc(bx, by, 2.7, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Falling snow + custom released Nakaya crystals
    for (var fi = 0; fi < globe.flakes.length; fi++) {
      var fl = globe.flakes[fi];
      var fx = cx + (fl.x - 0.5) * r * 2;
      var fy = cy + (fl.y - 0.5) * r * 2;
      if (fl.custom) {
        ctx.save();
        ctx.translate(fx, fy);
        ctx.rotate(t * 0.5 + fl.phase);
        drawCrystalIcon(ctx, 0, 0, 11, fl.custom.temp, fl.custom.sat, fl.custom.seed, '#ffe58f');
        ctx.restore();
      } else {
        ctx.fillStyle = 'rgba(244, 250, 255, ' + fl.alpha.toFixed(3) + ')';
        ctx.beginPath();
        ctx.arc(fx, fy, fl.r, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // Fairy sparks
    for (var sp = 0; sp < globe.sparks.length; sp++) {
      var pk = globe.sparks[sp];
      ctx.globalAlpha = Math.max(0, pk.life);
      ctx.fillStyle = pk.color;
      ctx.beginPath();
      ctx.arc(pk.x, pk.y, pk.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Glass rim inner shadow & specular highlight
    var glassGrad = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.32, r * 0.1, cx, cy, r);
    glassGrad.addColorStop(0, 'rgba(255, 255, 255, 0.14)');
    glassGrad.addColorStop(0.65, 'rgba(255, 255, 255, 0)');
    glassGrad.addColorStop(0.94, 'rgba(130, 185, 255, 0.12)');
    glassGrad.addColorStop(1, 'rgba(210, 232, 255, 0.35)');
    ctx.fillStyle = glassGrad;
    ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

    ctx.strokeStyle = 'rgba(255, 255, 255, 0.28)';
    ctx.lineWidth = Math.max(3, r * 0.025);
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(cx, cy, r * 0.88, Math.PI * 1.12, Math.PI * 1.42);
    ctx.stroke();

    ctx.restore(); // end sphere clip

    // Outer glass stroke
    ctx.strokeStyle = 'rgba(205, 229, 255, 0.42)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();

    // Mahogany & brass pedestal base
    var baseTopY = cy + r * 0.78;
    var baseH = r * 0.34;
    var baseTopW = r * 0.72;
    var baseBotW = r * 0.90;
    var wood = ctx.createLinearGradient(cx - baseBotW, baseTopY, cx + baseBotW, baseTopY);
    wood.addColorStop(0, '#2a1510');
    wood.addColorStop(0.3, '#5c2f22');
    wood.addColorStop(0.55, '#723b2a');
    wood.addColorStop(1, '#27130f');
    ctx.fillStyle = wood;
    ctx.beginPath();
    ctx.moveTo(cx - baseTopW, baseTopY);
    ctx.lineTo(cx + baseTopW, baseTopY);
    ctx.lineTo(cx + baseBotW, baseTopY + baseH);
    ctx.quadraticCurveTo(cx, baseTopY + baseH + 10, cx - baseBotW, baseTopY + baseH);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = 'rgba(246, 201, 69, 0.55)';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Brass nameplate
    var plateW = r * 0.96;
    var plateH = Math.max(18, r * 0.14);
    var plateY = baseTopY + baseH * 0.34;
    var brass = ctx.createLinearGradient(cx - plateW * 0.5, plateY, cx + plateW * 0.5, plateY);
    brass.addColorStop(0, '#9c6e1b');
    brass.addColorStop(0.5, '#f8d774');
    brass.addColorStop(1, '#9c6e1b');
    ctx.fillStyle = brass;
    ctx.beginPath();
    ctx.roundRect(cx - plateW * 0.5, plateY, plateW, plateH, 5);
    ctx.fill();

    ctx.fillStyle = '#241509';
    ctx.font = '700 ' + Math.max(9, Math.round(plateH * 0.52)) + 'px -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('NORTH POLE LABS  ·  2026', cx, plateY + plateH * 0.52);
  }

  // --- Mode 2: Sleigh Run: Midnight Delivery (Engineering + Biz Dev!) ---
  var HIGH_SCORE_KEY = 'staff.holiday.sleighHighScore.v1';
  var sleigh = {
    state: 'ready', // ready | playing | gameover
    score: 0,
    highScore: Number(window.localStorage.getItem(HIGH_SCORE_KEY) || '0') || 0,
    streak: 0,
    bestStreak: 0,
    delivered: 0,
    lives: 3,
    distance: 0,
    y: 0.35,
    vy: 0,
    invuln: 0,
    dropCooldown: 0,
    keys: { up: false, down: false },
    pointerSteerY: null,
    // Power-up timers (seconds)
    turbo: 0,
    beam: 0,
    magnet: 0,
    draftBoost: 0,
    // Entities
    houses: [],
    presents: [],
    bells: [],
    powerups: [],
    squalls: [],
    drafts: [],
    popups: [],
    snow: []
  };

  function initSleighSnow() {
    sleigh.snow = [];
    var n = REDUCED_MOTION ? 45 : 110;
    for (var i = 0; i < n; i++) {
      sleigh.snow.push({
        x: Math.random(),
        y: Math.random(),
        r: 1 + Math.random() * 2,
        spd: 0.16 + Math.random() * 0.28
      });
    }
  }

  function spawnHouse(xPos) {
    var hw = 78 + Math.random() * 44;
    var hh = 64 + Math.random() * 44;
    var chimOffset = 0.22 + Math.random() * 0.56;
    return {
      x: xPos,
      w: hw,
      h: hh,
      chimX: chimOffset * hw,
      chimW: 18,
      lit: false,
      hue: Math.floor(Math.random() * 3)
    };
  }

  function resetSleighGame() {
    sleigh.state = 'playing';
    sleigh.score = 0;
    sleigh.streak = 0;
    sleigh.bestStreak = 0;
    sleigh.delivered = 0;
    sleigh.lives = 3;
    sleigh.distance = 0;
    sleigh.y = H * 0.32;
    sleigh.vy = 0;
    sleigh.invuln = 0;
    sleigh.dropCooldown = 0;
    sleigh.turbo = 0;
    sleigh.beam = 0;
    sleigh.magnet = 0;
    sleigh.draftBoost = 0;
    sleigh.presents = [];
    sleigh.bells = [];
    sleigh.powerups = [];
    sleigh.squalls = [];
    sleigh.drafts = [];
    sleigh.popups = [];
    sleigh.houses = [];

    var x = W * 0.32;
    while (x < W + 340) {
      var h = spawnHouse(x);
      sleigh.houses.push(h);
      x += h.w + 46 + Math.random() * 68;
    }

    if (overlayEl) overlayEl.classList.add('hidden');
    updateSleighHud();
    updateHolidayKpis();
  }

  function dropPresent() {
    if (mode !== 'sleigh' || sleigh.state !== 'playing' || sleigh.dropCooldown > 0) return;
    var sx = W * 0.22;
    var speed = getSleighScrollSpeed();
    sleigh.presents.push({
      x: sx + 8,
      y: sleigh.y + 12,
      vx: speed * 0.24,
      vy: 45,
      rot: 0,
      color: ['#ef5b6c', '#4be3b0', '#f6c945', '#6aa8ff'][Math.floor(Math.random() * 4)]
    });
    sleigh.dropCooldown = sleigh.turbo > 0 ? 0.18 : 0.28;
    playWhoosh(523.25);
  }

  function getSleighScrollSpeed() {
    var base = 155 + Math.min(130, sleigh.delivered * 4.5);
    if (sleigh.turbo > 0) base *= 1.45;
    if (sleigh.draftBoost > 0) base *= 1.22;
    return base;
  }

  function addSleighPopup(x, y, text, color) {
    sleigh.popups.push({
      x: x,
      y: y,
      text: text,
      color: color || '#f6c945',
      life: 1.2
    });
  }

  function updateHolidayKpis() {
    var cprEl = document.getElementById('kpi-cpr');
    var hayEl = document.getElementById('kpi-hay');
    var convEl = document.getElementById('kpi-conv');
    var bestEl = document.getElementById('kpi-best');
    if (cprEl) {
      var cpr = sleigh.delivered > 0 ? (2.0 + Math.min(3.5, sleigh.bestStreak * 0.45)).toFixed(1) : '2.4';
      cprEl.textContent = cpr + ' / roof';
    }
    if (hayEl) {
      var burn = sleigh.turbo > 0 ? '4.8' : (1.8 + Math.min(1.4, sleigh.distance * 0.002)).toFixed(1);
      hayEl.textContent = burn + ' carrots/mi';
    }
    if (convEl) {
      var pct = 900 + sleigh.delivered * 12;
      convEl.textContent = '+' + pct + '%';
    }
    if (bestEl) {
      bestEl.textContent = String(sleigh.highScore);
    }
  }

  function updateSleighHud() {
    if (!hudEl) return;
    if (mode !== 'sleigh') {
      hudEl.classList.add('hidden');
      return;
    }
    hudEl.classList.remove('hidden');
    var mult = Math.min(5, 1 + Math.floor(sleigh.streak / 2));
    var hearts = '';
    for (var i = 0; i < sleigh.lives; i++) hearts += '♥ ';
    var powers = [];
    if (sleigh.turbo > 0) powers.push('Cocoa Turbo ' + Math.ceil(sleigh.turbo) + 's');
    if (sleigh.beam > 0) powers.push('Rudolph Beam ' + Math.ceil(sleigh.beam) + 's');
    if (sleigh.magnet > 0) powers.push('Jingle Magnet ' + Math.ceil(sleigh.magnet) + 's');

    var leftHtml =
      '<div class="hud-group">' +
      '<span class="hud-chip tabular">Score <strong>' + sleigh.score + '</strong></span>' +
      '<span class="hud-chip tabular">Streak <strong>' + sleigh.streak + ' (' + mult + 'x)</strong></span>' +
      '<span class="hud-chip tabular">Gifts <strong>' + sleigh.delivered + '</strong></span>' +
      '</div>';
    var rightHtml =
      '<div class="hud-group">' +
      powers.map(function (p) { return '<span class="hud-chip is-power">' + p + '</span>'; }).join('') +
      '<span class="hud-chip"><strong>' + (hearts.trim() || '0') + '</strong></span>' +
      '</div>';
    hudEl.innerHTML = leftHtml + rightHtml;
  }

  function updateSleigh(dt) {
    var speed = getSleighScrollSpeed();

    // Snow always drifts
    for (var i = 0; i < sleigh.snow.length; i++) {
      var sf = sleigh.snow[i];
      sf.x -= (sf.spd + (sleigh.state === 'playing' ? speed / 950 : 0.08)) * dt;
      sf.y += sf.spd * 0.45 * dt;
      if (sf.x < -0.02) { sf.x = 1.02; sf.y = Math.random(); }
      if (sf.y > 1.02) { sf.y = -0.02; sf.x = Math.random(); }
    }

    if (sleigh.state !== 'playing') return;

    sleigh.distance += speed * dt * 0.02;
    if (sleigh.dropCooldown > 0) sleigh.dropCooldown -= dt;
    if (sleigh.invuln > 0) sleigh.invuln -= dt;
    if (sleigh.turbo > 0) sleigh.turbo = Math.max(0, sleigh.turbo - dt);
    if (sleigh.beam > 0) sleigh.beam = Math.max(0, sleigh.beam - dt);
    if (sleigh.magnet > 0) sleigh.magnet = Math.max(0, sleigh.magnet - dt);
    if (sleigh.draftBoost > 0) sleigh.draftBoost = Math.max(0, sleigh.draftBoost - dt);

    // Steering
    var targetVy = 0;
    if (sleigh.keys.up) targetVy -= 240;
    if (sleigh.keys.down) targetVy += 240;
    if (sleigh.pointerSteerY !== null) {
      var diff = sleigh.pointerSteerY - sleigh.y;
      targetVy = Math.max(-280, Math.min(280, diff * 5.2));
    }
    sleigh.vy += (targetVy - sleigh.vy) * Math.min(1, dt * 10);
    sleigh.y += sleigh.vy * dt;
    var minY = 56;
    var maxY = H - 148;
    if (sleigh.y < minY) { sleigh.y = minY; sleigh.vy = 0; }
    if (sleigh.y > maxY) { sleigh.y = maxY; sleigh.vy = 0; }

    var sx = W * 0.22;

    // Houses scroll & spawn
    var maxHouseX = 0;
    for (var hi = sleigh.houses.length - 1; hi >= 0; hi--) {
      var h = sleigh.houses[hi];
      h.x -= speed * dt;
      if (h.x + h.w > maxHouseX) maxHouseX = h.x + h.w;
      if (h.x + h.w < -40) {
        if (!h.lit && sleigh.streak > 0) {
          sleigh.streak = 0;
        }
        sleigh.houses.splice(hi, 1);
      }
    }
    while (maxHouseX < W + 240) {
      var nx = maxHouseX + 52 + Math.random() * 78;
      var nh = spawnHouse(nx);
      sleigh.houses.push(nh);
      maxHouseX = nh.x + nh.w;

      // Occasional church bell above a house
      if (Math.random() < 0.34) {
        sleigh.bells.push({
          x: nh.x + nh.w * 0.5,
          y: Math.max(85, H - nh.h - 95 - Math.random() * 65),
          rung: false
        });
      }
      // Occasional low wind-draft ribbon
      if (Math.random() < 0.28) {
        sleigh.drafts.push({
          x: nh.x + 20,
          y: H - nh.h - 56,
          w: 95,
          used: false
        });
      }
      // Occasional Engineering power-up
      if (Math.random() < 0.22) {
        var kinds = ['turbo', 'beam', 'magnet'];
        sleigh.powerups.push({
          x: nh.x + nh.w * 0.4,
          y: 78 + Math.random() * Math.max(60, H - 250),
          kind: kinds[Math.floor(Math.random() * kinds.length)]
        });
      }
      // Occasional snow squall obstacle
      if (Math.random() < 0.42 && sleigh.distance > 2) {
        sleigh.squalls.push({
          x: nh.x + nh.w + 20,
          y: 72 + Math.random() * Math.max(60, H - 235),
          r: 17 + Math.random() * 8
        });
      }
    }

    // Wind drafts
    for (var di = sleigh.drafts.length - 1; di >= 0; di--) {
      var dr = sleigh.drafts[di];
      dr.x -= speed * dt;
      if (!dr.used && Math.abs(sx - (dr.x + dr.w * 0.5)) < dr.w * 0.55 && Math.abs(sleigh.y - dr.y) < 30) {
        dr.used = true;
        sleigh.draftBoost = 2.4;
        sleigh.score += 25;
        addSleighPopup(sx, sleigh.y - 20, 'Wind Draft +25!', '#7ef5ce');
        playWhoosh(659.25);
      }
      if (dr.x + dr.w < -40) sleigh.drafts.splice(di, 1);
    }

    // Church bells (bell chime bounce!)
    for (var bi = sleigh.bells.length - 1; bi >= 0; bi--) {
      var bl = sleigh.bells[bi];
      bl.x -= speed * dt;
      if (!bl.rung && Math.hypot(sx - bl.x, sleigh.y - bl.y) < 34) {
        bl.rung = true;
        sleigh.vy = -120;
        sleigh.score += 40;
        addSleighPopup(bl.x, bl.y - 16, 'Bell Chime Bounce +40!', '#ffe58f');
        if (musicOn) {
          playBell(880, 0.7, 0.12, 0);
          playBell(1046.5, 0.6, 0.08, 0.08);
        }
        // Nudge active presents toward nearest chimney
        sleigh.presents.forEach(function (pr) {
          var bestH = null;
          var bestDist = 180;
          sleigh.houses.forEach(function (hh) {
            if (hh.lit) return;
            var cx2 = hh.x + hh.chimX + hh.chimW * 0.5;
            var d = Math.abs(cx2 - pr.x);
            if (d < bestDist) { bestDist = d; bestH = hh; }
          });
          if (bestH) {
            var tx = bestH.x + bestH.chimX + bestH.chimW * 0.5;
            pr.vx += (tx - pr.x) * 1.4;
          }
        });
      }
      if (bl.x < -40) sleigh.bells.splice(bi, 1);
    }

    // Power-ups
    for (var pi = sleigh.powerups.length - 1; pi >= 0; pi--) {
      var pu = sleigh.powerups[pi];
      pu.x -= speed * dt;
      if (Math.hypot(sx - pu.x, sleigh.y - pu.y) < 34) {
        if (pu.kind === 'turbo') {
          sleigh.turbo = 5;
          sleigh.squalls = [];
          addSleighPopup(pu.x, pu.y - 14, 'Cocoa Turbo! (5s)', '#f6c945');
        } else if (pu.kind === 'beam') {
          sleigh.beam = 8;
          addSleighPopup(pu.x, pu.y - 14, 'Rudolph Beam! (8s)', '#ffd166');
        } else {
          sleigh.magnet = 6;
          addSleighPopup(pu.x, pu.y - 14, 'Jingle Magnet! (6s)', '#4be3b0');
        }
        playComboChord(3);
        sleigh.powerups.splice(pi, 1);
        continue;
      }
      if (pu.x < -40) sleigh.powerups.splice(pi, 1);
    }

    // Snow squall hazards
    for (var qi = sleigh.squalls.length - 1; qi >= 0; qi--) {
      var sq = sleigh.squalls[qi];
      sq.x -= speed * 1.08 * dt;
      if (sleigh.invuln <= 0 && sleigh.turbo <= 0 && Math.hypot(sx - sq.x, sleigh.y - sq.y) < sq.r + 16) {
        sleigh.lives -= 1;
        sleigh.streak = 0;
        sleigh.invuln = 1.6;
        sleigh.squalls.splice(qi, 1);
        addSleighPopup(sx, sleigh.y - 18, 'Snow Squall!', '#ef5b6c');
        playWhoosh(240);
        if (sleigh.lives <= 0) {
          endSleighGame();
          return;
        }
        continue;
      }
      if (sq.x < -50) sleigh.squalls.splice(qi, 1);
    }

    // Presents physics & chimney collision
    for (var pri = sleigh.presents.length - 1; pri >= 0; pri--) {
      var pr = sleigh.presents[pri];
      pr.vy += 380 * dt;

      // Jingle Magnet gently guides presents to nearby unlit chimneys
      if (sleigh.magnet > 0) {
        var nearest = null;
        var nearDist = 170;
        for (var j = 0; j < sleigh.houses.length; j++) {
          var cand = sleigh.houses[j];
          if (cand.lit) continue;
          var chx = cand.x + cand.chimX + cand.chimW * 0.5;
          var chy = H - cand.h - 14;
          var dist = Math.hypot(chx - pr.x, chy - pr.y);
          if (dist < nearDist) { nearDist = dist; nearest = { x: chx, y: chy }; }
        }
        if (nearest) {
          pr.vx += (nearest.x - pr.x) * 7.5 * dt;
        }
      }

      pr.x += (pr.vx - speed * 0.22) * dt;
      pr.y += pr.vy * dt;
      pr.rot += 4.2 * dt;

      var hit = false;
      for (var hj = 0; hj < sleigh.houses.length; hj++) {
        var hs = sleigh.houses[hj];
        if (hs.lit) continue;
        var cx3 = hs.x + hs.chimX + hs.chimW * 0.5;
        var topChimY = H - hs.h - 24;
        if (Math.abs(pr.x - cx3) < (sleigh.magnet > 0 ? 32 : 24) && pr.y >= topChimY - 8 && pr.y <= H - hs.h + 24) {
          hs.lit = true;
          hit = true;
          sleigh.delivered += 1;
          sleigh.streak += 1;
          if (sleigh.streak > sleigh.bestStreak) sleigh.bestStreak = sleigh.streak;
          var mult = Math.min(5, 1 + Math.floor(sleigh.streak / 2));
          var pts = 100 * mult;
          sleigh.score += pts;
          if (sleigh.score > sleigh.highScore) {
            sleigh.highScore = sleigh.score;
            try { window.localStorage.setItem(HIGH_SCORE_KEY, String(sleigh.highScore)); } catch (_e) {}
          }
          var callout = COMBO_CALLOUTS[(sleigh.delivered - 1) % COMBO_CALLOUTS.length];
          addSleighPopup(cx3, topChimY - 12, callout + ' +' + pts, '#f6c945');
          playComboChord(sleigh.streak);
          break;
        }
      }
      if (hit || pr.y > H + 20) {
        sleigh.presents.splice(pri, 1);
      }
    }

    // Popups
    for (var pp = sleigh.popups.length - 1; pp >= 0; pp--) {
      sleigh.popups[pp].y -= 32 * dt;
      sleigh.popups[pp].life -= dt;
      if (sleigh.popups[pp].life <= 0) sleigh.popups.splice(pp, 1);
    }

    updateSleighHud();
    updateHolidayKpis();
  }

  function endSleighGame() {
    sleigh.state = 'gameover';
    updateSleighHud();
    updateHolidayKpis();
    if (overlayTitle) overlayTitle.textContent = 'Midnight Run Complete!';
    if (overlayBody) {
      overlayBody.textContent =
        'Score ' + sleigh.score + ' · ' + sleigh.delivered + ' gifts delivered · Best streak ' +
        sleigh.bestStreak + 'x · High score ' + sleigh.highScore + '.';
    }
    if (overlayStartBtn) overlayStartBtn.textContent = 'Fly Again';
    if (overlayEl) overlayEl.classList.remove('hidden');
  }

  function renderSleigh(t) {
    // Winter aurora sky
    var sky = ctx.createLinearGradient(0, 0, 0, H);
    sky.addColorStop(0, '#050d1e');
    sky.addColorStop(0.6, '#10264a');
    sky.addColorStop(1, '#1c3b66');
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, W, H);

    drawAurora(W * 0.5, 18, W * 1.15, H * 0.36, 0.72, t);

    // Moon
    ctx.fillStyle = '#fff3c4';
    ctx.beginPath();
    ctx.arc(W - 76, 62, 24, 0, Math.PI * 2);
    ctx.fill();

    // Snowflakes
    ctx.fillStyle = 'rgba(240, 248, 255, 0.75)';
    for (var i = 0; i < sleigh.snow.length; i++) {
      var sf = sleigh.snow[i];
      ctx.beginPath();
      ctx.arc(sf.x * W, sf.y * H, sf.r, 0, Math.PI * 2);
      ctx.fill();
    }

    // Ground snow
    ctx.fillStyle = '#d8e9fc';
    ctx.fillRect(0, H - 24, W, 24);

    // Houses & glowing chimneys
    var houseColors = ['#382630', '#2b354a', '#422c24'];
    var stringColors = ['#ff6b7b', '#ffd166', '#4be3b0', '#70b5ff'];
    for (var hi = 0; hi < sleigh.houses.length; hi++) {
      var h = sleigh.houses[hi];
      var topY = H - h.h;

      // Chimney
      var chX = h.x + h.chimX;
      ctx.fillStyle = h.lit ? '#8e4a3b' : '#63372e';
      ctx.fillRect(chX, topY - 22, h.chimW, 28);
      // Glowing target halo on unlit chimneys
      if (!h.lit) {
        var pulse = 0.55 + 0.45 * Math.sin(t * 5 + hi);
        ctx.fillStyle = 'rgba(246, 201, 69, ' + (0.45 * pulse).toFixed(3) + ')';
        ctx.beginPath();
        ctx.arc(chX + h.chimW * 0.5, topY - 22, 13, 0, Math.PI * 2);
        ctx.fill();
      }

      // House body
      ctx.fillStyle = houseColors[h.hue % houseColors.length];
      ctx.fillRect(h.x, topY, h.w, h.h - 14);

      // Snow roof
      ctx.strokeStyle = '#edf6ff';
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.moveTo(h.x - 5, topY + 2);
      ctx.lineTo(h.x + h.w + 5, topY + 2);
      ctx.stroke();

      // Warm windows (brighter once delivered!)
      ctx.fillStyle = h.lit ? '#ffd97a' : 'rgba(255, 205, 110, 0.55)';
      ctx.fillRect(h.x + 14, topY + 18, 16, 18);
      ctx.fillRect(h.x + h.w - 30, topY + 18, 16, 18);

      // Rooftop string lights illuminate when house is lit OR streak >= 2!
      if (h.lit || sleigh.streak >= 2) {
        for (var lb = 0; lb < 6; lb++) {
          var lx = h.x + 6 + (lb / 5) * (h.w - 12);
          ctx.fillStyle = stringColors[(lb + hi) % stringColors.length];
          ctx.beginPath();
          ctx.arc(lx, topY + 7, 2.7, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }

    // Wind draft ribbons
    for (var di = 0; di < sleigh.drafts.length; di++) {
      var dr = sleigh.drafts[di];
      if (dr.used) continue;
      ctx.strokeStyle = 'rgba(126, 245, 206, 0.65)';
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(dr.x, dr.y);
      ctx.quadraticCurveTo(dr.x + dr.w * 0.5, dr.y - 10, dr.x + dr.w, dr.y);
      ctx.stroke();
    }

    // Church bells
    for (var bi = 0; bi < sleigh.bells.length; bi++) {
      var bl = sleigh.bells[bi];
      ctx.save();
      ctx.translate(bl.x, bl.y);
      ctx.fillStyle = bl.rung ? '#7ef5ce' : '#f6c945';
      ctx.beginPath();
      ctx.arc(0, -4, 9, Math.PI, 0);
      ctx.lineTo(12, 8);
      ctx.lineTo(-12, 8);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.arc(0, 10, 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // Power-ups
    for (var pi = 0; pi < sleigh.powerups.length; pi++) {
      var pu = sleigh.powerups[pi];
      ctx.save();
      ctx.translate(pu.x, pu.y + Math.sin(t * 4 + pi) * 4);
      var col = pu.kind === 'turbo' ? '#f6c945' : (pu.kind === 'beam' ? '#ff9f43' : '#4be3b0');
      var lbl = pu.kind === 'turbo' ? 'C' : (pu.kind === 'beam' ? 'R' : 'M');
      ctx.fillStyle = 'rgba(12, 28, 52, 0.88)';
      ctx.strokeStyle = col;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(0, 0, 14, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = col;
      ctx.font = '700 12px -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(lbl, 0, 1);
      ctx.restore();
    }

    // Snow squalls
    for (var qi = 0; qi < sleigh.squalls.length; qi++) {
      var sq = sleigh.squalls[qi];
      ctx.save();
      ctx.translate(sq.x, sq.y);
      ctx.rotate(t * 3.2);
      ctx.strokeStyle = 'rgba(170, 210, 255, 0.85)';
      ctx.fillStyle = 'rgba(62, 104, 165, 0.55)';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(0, 0, sq.r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(0, 0, sq.r * 0.55, 0, Math.PI * 1.4);
      ctx.stroke();
      ctx.restore();
    }

    // Rudolph Beam drop-arc preview!
    var sx = W * 0.22;
    if (sleigh.beam > 0 && sleigh.state === 'playing') {
      var spd = getSleighScrollSpeed();
      var vx0 = spd * 0.24 - spd * 0.22;
      var vy0 = 45;
      ctx.save();
      ctx.strokeStyle = 'rgba(246, 201, 69, 0.82)';
      ctx.lineWidth = 2.2;
      ctx.setLineDash([5, 6]);
      ctx.beginPath();
      ctx.moveTo(sx + 8, sleigh.y + 12);
      for (var step = 1; step <= 18; step++) {
        var tt = step * 0.08;
        var px2 = sx + 8 + vx0 * tt;
        var py2 = sleigh.y + 12 + vy0 * tt + 0.5 * 380 * tt * tt;
        ctx.lineTo(px2, py2);
        if (py2 > H - 24) break;
      }
      ctx.stroke();
      ctx.restore();
    }

    // Falling presents
    for (var pri = 0; pri < sleigh.presents.length; pri++) {
      var pr = sleigh.presents[pri];
      ctx.save();
      ctx.translate(pr.x, pr.y);
      ctx.rotate(pr.rot);
      ctx.fillStyle = pr.color;
      ctx.fillRect(-7, -7, 14, 14);
      ctx.fillStyle = '#fff5cc';
      ctx.fillRect(-2, -7, 4, 14);
      ctx.fillRect(-7, -2, 14, 4);
      ctx.restore();
    }

    // Santa's Sleigh + Rudolph!
    if (sleigh.invuln <= 0 || Math.floor(t * 14) % 2 === 0) {
      ctx.save();
      ctx.translate(sx, sleigh.y);
      ctx.rotate(Math.max(-0.22, Math.min(0.22, sleigh.vy * 0.0008)));

      // Turbo trail
      if (sleigh.turbo > 0 || sleigh.draftBoost > 0) {
        ctx.strokeStyle = sleigh.turbo > 0 ? 'rgba(246, 201, 69, 0.7)' : 'rgba(126, 245, 206, 0.6)';
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.moveTo(-24, 2);
        ctx.lineTo(-56, 2 + Math.sin(t * 18) * 4);
        ctx.stroke();
      }

      // Gold runners
      ctx.strokeStyle = '#f6c945';
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      ctx.moveTo(-22, 11);
      ctx.lineTo(14, 11);
      ctx.quadraticCurveTo(22, 11, 22, 4);
      ctx.stroke();

      // Red sleigh hull
      ctx.fillStyle = '#d93848';
      ctx.beginPath();
      ctx.moveTo(-20, 7);
      ctx.lineTo(14, 7);
      ctx.lineTo(18, -3);
      ctx.lineTo(-14, -3);
      ctx.lineTo(-22, -10);
      ctx.closePath();
      ctx.fill();

      // Santa hat hint
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.arc(-4, -9, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#ef4444';
      ctx.beginPath();
      ctx.moveTo(-9, -10);
      ctx.lineTo(-1, -18);
      ctx.lineTo(2, -10);
      ctx.closePath();
      ctx.fill();

      // Lead reindeer + glowing Rudolph nose!
      ctx.strokeStyle = 'rgba(246, 201, 69, 0.55)';
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(15, 0);
      ctx.lineTo(30, -2);
      ctx.stroke();

      ctx.fillStyle = '#8b5a3c';
      ctx.beginPath();
      ctx.ellipse(36, -2, 8, 4.5, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.arc(44, -6, 3.8, 0, Math.PI * 2);
      ctx.fill();
      // Glowing nose
      ctx.fillStyle = '#ff4b5c';
      ctx.beginPath();
      ctx.arc(48, -6, sleigh.beam > 0 ? 4.2 : 2.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // Floating combo callouts
    for (var pp = 0; pp < sleigh.popups.length; pp++) {
      var pop = sleigh.popups[pp];
      ctx.save();
      ctx.globalAlpha = Math.max(0, Math.min(1, pop.life));
      ctx.fillStyle = pop.color;
      ctx.font = '700 14px -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(pop.text, pop.x, pop.y);
      ctx.restore();
    }
  }

  // --- Mode 3: Nakaya Snowflake Lab (Research Director!) ---
  var lab = {
    temp: -15,
    sat: 0.88,
    seed: 2026
  };

  function classifyNakaya(temp, sat) {
    if (temp >= -3.5) return NAKAYA_REGIMES[0];
    if (temp >= -6.5) return sat >= 0.62 ? NAKAYA_REGIMES[1] : NAKAYA_REGIMES[2];
    if (temp >= -10) return NAKAYA_REGIMES[2];
    if (temp >= -17 && sat >= 0.66) return NAKAYA_REGIMES[4];
    return NAKAYA_REGIMES[3];
  }

  function drawCrystalIcon(c, cx, cy, radius, temp, sat, seed, strokeCol) {
    var reg = classifyNakaya(temp, sat);
    var rnd = mulberry32(seed || 2026);
    c.save();
    c.translate(cx, cy);
    c.strokeStyle = strokeCol || '#dff4ff';
    c.fillStyle = 'rgba(186, 232, 255, 0.24)';
    c.lineCap = 'round';
    c.lineJoin = 'round';

    if (reg.id === 'needles' || reg.id === 'hollow-columns') {
      // Prismatic c-axis ice crystal
      var aspect = reg.id === 'needles' ? 0.14 : 0.34;
      var hw = radius * aspect;
      var hh = radius * 0.92;
      c.lineWidth = Math.max(1.4, radius * 0.032);
      c.beginPath();
      c.moveTo(-hw, -hh);
      c.lineTo(hw, -hh);
      c.lineTo(hw * 1.15, 0);
      c.lineTo(hw, hh);
      c.lineTo(-hw, hh);
      c.lineTo(-hw * 1.15, 0);
      c.closePath();
      c.fill();
      c.stroke();

      // Hollow end cavities
      c.strokeStyle = 'rgba(255, 255, 255, 0.65)';
      c.lineWidth = Math.max(1, radius * 0.018);
      c.beginPath();
      c.moveTo(-hw * 0.72, -hh);
      c.lineTo(0, -hh * 0.35);
      c.lineTo(hw * 0.72, -hh);
      c.moveTo(-hw * 0.72, hh);
      c.lineTo(0, hh * 0.35);
      c.lineTo(hw * 0.72, hh);
      c.stroke();
      c.restore();
      return;
    }

    if (reg.id === 'thin-plates') {
      // Crisp concentric hexagonal plates
      c.lineWidth = Math.max(1.4, radius * 0.025);
      for (var ring = 3; ring >= 1; ring--) {
        var rr = radius * (0.28 + ring * 0.22);
        c.beginPath();
        for (var k = 0; k < 6; k++) {
          var a = (k * Math.PI) / 3;
          var px = Math.cos(a) * rr;
          var py = Math.sin(a) * rr;
          if (k === 0) c.moveTo(px, py);
          else c.lineTo(px, py);
        }
        c.closePath();
        if (ring === 3) c.fill();
        c.stroke();
      }
      c.restore();
      return;
    }

    // 6-fold sector plates or stellar dendrites
    var isDendrite = reg.id === 'stellar-dendrites';
    var branchCount = isDendrite ? (4 + Math.floor(sat * 4)) : 3;
    var branchParams = [];
    for (var b = 0; b < branchCount; b++) {
      branchParams.push({
        pos: 0.24 + (b / Math.max(1, branchCount)) * 0.66,
        len: (isDendrite ? 0.28 : 0.20) * (1.15 - b * 0.11) * (0.75 + rnd() * 0.45),
        sub: isDendrite && rnd() > 0.35
      });
    }

    // Central hexagonal core
    var coreR = radius * (isDendrite ? 0.18 : 0.38);
    c.lineWidth = Math.max(1.2, radius * 0.022);
    c.beginPath();
    for (var ck = 0; ck < 6; ck++) {
      var ca = (ck * Math.PI) / 3;
      var cx2 = Math.cos(ca) * coreR;
      var cy2 = Math.sin(ca) * coreR;
      if (ck === 0) c.moveTo(cx2, cy2);
      else c.lineTo(cx2, cy2);
    }
    c.closePath();
    c.fill();
    c.stroke();

    // Six symmetric arms
    for (var arm = 0; arm < 6; arm++) {
      c.save();
      c.rotate((arm * Math.PI) / 3);
      if (!isDendrite) {
        // Broad sector-plate lobes
        c.beginPath();
        c.moveTo(0, 0);
        c.lineTo(radius * 0.56, -radius * 0.22);
        c.lineTo(radius * 0.94, 0);
        c.lineTo(radius * 0.56, radius * 0.22);
        c.closePath();
        c.fill();
        c.stroke();
      }
      c.lineWidth = Math.max(1.3, radius * (isDendrite ? 0.024 : 0.018));
      c.beginPath();
      c.moveTo(0, 0);
      c.lineTo(radius, 0);
      c.stroke();

      for (var bi = 0; bi < branchParams.length; bi++) {
        var bp = branchParams[bi];
        var bx = radius * bp.pos;
        var bl = radius * bp.len;
        c.lineWidth = Math.max(1, radius * 0.016);
        [-1, 1].forEach(function (side) {
          var ex = bx + Math.cos(Math.PI / 3) * bl;
          var ey = side * Math.sin(Math.PI / 3) * bl;
          c.beginPath();
          c.moveTo(bx, 0);
          c.lineTo(ex, ey);
          c.stroke();
          if (bp.sub && radius > 30) {
            var mx = (bx + ex) * 0.55;
            var my = ey * 0.55;
            var sl = bl * 0.38;
            c.beginPath();
            c.moveTo(mx, my);
            c.lineTo(mx + sl, my);
            c.moveTo(mx, my);
            c.lineTo(mx + Math.cos(Math.PI / 3) * sl, my + side * Math.sin(Math.PI / 3) * sl);
            c.stroke();
          }
        });
      }
      c.restore();
    }
    c.restore();
  }

  function renderLab(t) {
    var bg = ctx.createRadialGradient(W * 0.5, H * 0.5, 18, W * 0.5, H * 0.5, Math.max(W, H) * 0.65);
    bg.addColorStop(0, '#132d56');
    bg.addColorStop(0.65, '#09172e');
    bg.addColorStop(1, '#050c19');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // Subtle microscope reticle
    var cx = W * 0.5;
    var cy = H * 0.5;
    var rad = Math.min(W, H) * 0.36;
    ctx.strokeStyle = 'rgba(186, 214, 255, 0.12)';
    ctx.lineWidth = 1;
    [0.5, 0.85, 1.12].forEach(function (m) {
      ctx.beginPath();
      ctx.arc(cx, cy, rad * m, 0, Math.PI * 2);
      ctx.stroke();
    });

    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(REDUCED_MOTION ? 0 : Math.sin(t * 0.35) * 0.12);
    ctx.shadowColor = 'rgba(130, 216, 255, 0.55)';
    ctx.shadowBlur = 18;
    drawCrystalIcon(ctx, 0, 0, rad, lab.temp, lab.sat, lab.seed, '#eef9ff');
    ctx.restore();

    var reg = classifyNakaya(lab.temp, lab.sat);
    ctx.fillStyle = 'rgba(243, 247, 255, 0.88)';
    ctx.font = '600 13px -apple-system, sans-serif';
    ctx.textAlign = 'left';
    ctx.fillText(reg.name + '  ·  ' + lab.temp + ' °C  ·  Supersaturation ' + Math.round(lab.sat * 100) + '%', 16, H - 16);
  }

  function updateLabBadge() {
    var reg = classifyNakaya(lab.temp, lab.sat);
    var nEl = document.getElementById('lab-regime-name');
    var dEl = document.getElementById('lab-regime-desc');
    var tVal = document.getElementById('lab-temp-val');
    var sVal = document.getElementById('lab-sat-val');
    if (nEl) nEl.textContent = reg.name + ' (' + reg.range + ')';
    if (dEl) dEl.textContent = reg.desc;
    if (tVal) tVal.textContent = lab.temp + ' °C';
    if (sVal) sVal.textContent = Math.round(lab.sat * 100) + '%';
  }

  function releaseCrystalToGlobe() {
    var slot = globe.flakes[Math.floor(Math.random() * globe.flakes.length)];
    if (slot) {
      slot.custom = { temp: lab.temp, sat: lab.sat, seed: lab.seed };
      slot.y = 0.08;
      slot.x = 0.3 + Math.random() * 0.4;
    }
    setMode('globe');
    var g = getGlobeGeometry();
    spawnFairySparks(g.cx, g.cy - g.r * 0.35, 22, '#7ef5ce');
    playComboChord(4);
  }

  function downloadSnowflakeCard() {
    var off = document.createElement('canvas');
    off.width = 960;
    off.height = 720;
    var octx = off.getContext('2d');
    if (!octx) return;
    var bg = octx.createRadialGradient(480, 320, 40, 480, 360, 560);
    bg.addColorStop(0, '#173869');
    bg.addColorStop(1, '#061022');
    octx.fillStyle = bg;
    octx.fillRect(0, 0, 960, 720);

    octx.strokeStyle = 'rgba(246, 201, 69, 0.55)';
    octx.lineWidth = 4;
    octx.strokeRect(24, 24, 912, 672);

    octx.save();
    octx.shadowColor = 'rgba(130, 216, 255, 0.6)';
    octx.shadowBlur = 22;
    drawCrystalIcon(octx, 480, 315, 215, lab.temp, lab.sat, lab.seed, '#f0f9ff');
    octx.restore();

    var reg = classifyNakaya(lab.temp, lab.sat);
    octx.fillStyle = '#f6c945';
    octx.font = '700 30px -apple-system, sans-serif';
    octx.textAlign = 'center';
    octx.fillText('Happy Holidays 2026', 480, 595);
    octx.fillStyle = '#c8dcf7';
    octx.font = '500 18px -apple-system, sans-serif';
    octx.fillText(
      reg.name + '  ·  ' + lab.temp + ' °C  ·  Supersaturation ' + Math.round(lab.sat * 100) + '%  ·  North Pole Labs',
      480, 636
    );

    if (off.toBlob) {
      off.toBlob(function (blob) {
        if (!blob) return;
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = 'north-pole-snowflake-2026.png';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      }, 'image/png');
    }
  }

  // --- Mode Switching ---
  function setMode(nextMode) {
    mode = nextMode;
    document.querySelectorAll('.js-mode-btn').forEach(function (btn) {
      var active = btn.dataset.mode === mode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    var isTeam = mode === 'team';
    if (stageWrap) stageWrap.classList.toggle('hidden', isTeam);
    if (teamView) teamView.classList.toggle('hidden', !isTeam);

    if (toolbarGlobe) toolbarGlobe.classList.toggle('hidden', mode !== 'globe');
    if (toolbarSleigh) toolbarSleigh.classList.toggle('hidden', mode !== 'sleigh');
    if (toolbarLab) toolbarLab.classList.toggle('hidden', mode !== 'lab');
    if (mobileSleighControls) mobileSleighControls.classList.toggle('is-visible', mode === 'sleigh');

    if (sideGlobe) sideGlobe.classList.toggle('hidden', mode !== 'globe' && mode !== 'team');
    if (sideSleigh) sideSleigh.classList.toggle('hidden', mode !== 'sleigh');
    if (sideLab) sideLab.classList.toggle('hidden', mode !== 'lab');

    if (mode === 'sleigh') {
      if (sleigh.state !== 'playing') {
        if (overlayTitle) overlayTitle.textContent = 'Sleigh Run: Midnight Delivery';
        if (overlayBody) {
          overlayBody.textContent =
            'Steer with Up/Down (or drag) and press Space or tap to drop gifts down glowing chimneys. ' +
            'Build streaks for 2x to 5x multipliers, skim bells for chime bounces, and grab Cocoa Turbo, Rudolph Beam, or Jingle Magnet!';
        }
        if (overlayStartBtn) overlayStartBtn.textContent = 'Launch Sleigh';
        if (overlayEl) overlayEl.classList.remove('hidden');
      }
      updateSleighHud();
      updateHolidayKpis();
    } else {
      if (overlayEl) overlayEl.classList.add('hidden');
      if (hudEl) hudEl.classList.add('hidden');
    }

    if (!isTeam) {
      resizeCanvas();
    }
  }

  // --- Chime Piano Keyboard ---
  function highlightChimeKey(noteName) {
    var keyBtn = document.querySelector('.chime-key[data-note="' + noteName + '"]');
    if (!keyBtn) return;
    keyBtn.classList.add('is-lit');
    setTimeout(function () { keyBtn.classList.remove('is-lit'); }, 220);
  }

  document.querySelectorAll('.chime-key').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var note = btn.dataset.note || 'C5';
      var freq = NOTE_FREQ[note] || 523.25;
      playBell(freq, 0.85, 0.12, 0);
      highlightChimeKey(note);
      if (mode === 'globe') {
        var g = getGlobeGeometry();
        spawnFairySparks(
          g.cx + (Math.random() - 0.5) * g.r,
          g.cy + (Math.random() - 0.5) * g.r * 0.7,
          12,
          '#f6c945'
        );
      }
    });
  });

  // --- Interactive Christmas Break Unwind Checklist (Personal Operations!) ---
  var UNWIND_KEY = 'staff.holiday.unwind.v1';
  var savedUnwind = {};
  try {
    savedUnwind = JSON.parse(window.localStorage.getItem(UNWIND_KEY) || '{}') || {};
  } catch (_e) {
    savedUnwind = {};
  }

  document.querySelectorAll('.js-unwind-check').forEach(function (cb) {
    var id = cb.dataset.item || '';
    var row = cb.closest('.unwind-item');
    if (savedUnwind[id]) {
      cb.checked = true;
      if (row) row.classList.add('is-checked');
    }
    cb.addEventListener('change', function () {
      savedUnwind[id] = Boolean(cb.checked);
      if (row) row.classList.toggle('is-checked', cb.checked);
      try { window.localStorage.setItem(UNWIND_KEY, JSON.stringify(savedUnwind)); } catch (_e) {}
      if (cb.checked) {
        playBell(783.99, 0.45, 0.08, 0);
        playBell(1046.5, 0.55, 0.07, 0.07);
        if (mode === 'globe') {
          var g = getGlobeGeometry();
          spawnFairySparks(g.cx, g.cy - g.r * 0.2, 16, '#4be3b0');
        }
      }
    });
  });

  // --- Wire Controls ---
  document.querySelectorAll('.js-mode-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      setMode(btn.dataset.mode || 'globe');
    });
  });

  var musicBtn = document.getElementById('music-toggle-btn');
  if (musicBtn) {
    musicBtn.addEventListener('click', function () { setMusicEnabled(!musicOn); });
  }
  var tuneSel = document.getElementById('music-tune-select');
  if (tuneSel) {
    tuneSel.addEventListener('change', function () {
      activeTune = tuneSel.value || 'jingle';
      musicStep = 0;
      if (musicOn) stepMusicBox();
    });
  }

  var shakeBtn = document.getElementById('globe-shake-btn');
  if (shakeBtn) shakeBtn.addEventListener('click', shakeSnowglobe);

  var windSlider = document.getElementById('globe-wind');
  if (windSlider) {
    windSlider.addEventListener('input', function () {
      globe.wind = Number(windSlider.value) / 100;
      var v = document.getElementById('globe-wind-val');
      if (v) v.textContent = Math.round(globe.wind * 100) + '%';
    });
  }

  var auroraSlider = document.getElementById('globe-aurora');
  if (auroraSlider) {
    auroraSlider.addEventListener('input', function () {
      globe.aurora = Number(auroraSlider.value) / 100;
      var v = document.getElementById('globe-aurora-val');
      if (v) v.textContent = Math.round(globe.aurora * 100) + '%';
    });
  }

  var fireSlider = document.getElementById('globe-fire');
  if (fireSlider) {
    fireSlider.addEventListener('input', function () {
      globe.fireplace = Number(fireSlider.value) / 100;
      var v = document.getElementById('globe-fire-val');
      if (v) v.textContent = Math.round(globe.fireplace * 100) + '%';
    });
  }

  if (overlayStartBtn) overlayStartBtn.addEventListener('click', resetSleighGame);
  var sleighRestartBtn = document.getElementById('sleigh-restart-btn');
  if (sleighRestartBtn) sleighRestartBtn.addEventListener('click', resetSleighGame);
  var sleighDropBtn = document.getElementById('sleigh-drop-btn');
  if (sleighDropBtn) sleighDropBtn.addEventListener('click', dropPresent);

  var mUp = document.getElementById('m-sleigh-up');
  var mDown = document.getElementById('m-sleigh-down');
  var mDrop = document.getElementById('m-sleigh-drop');
  if (mUp) {
    mUp.addEventListener('pointerdown', function () { sleigh.keys.up = true; });
    mUp.addEventListener('pointerup', function () { sleigh.keys.up = false; });
    mUp.addEventListener('pointerleave', function () { sleigh.keys.up = false; });
  }
  if (mDown) {
    mDown.addEventListener('pointerdown', function () { sleigh.keys.down = true; });
    mDown.addEventListener('pointerup', function () { sleigh.keys.down = false; });
    mDown.addEventListener('pointerleave', function () { sleigh.keys.down = false; });
  }
  if (mDrop) mDrop.addEventListener('click', dropPresent);

  var labTemp = document.getElementById('lab-temp');
  var labSat = document.getElementById('lab-sat');
  if (labTemp) {
    labTemp.addEventListener('input', function () {
      lab.temp = Number(labTemp.value);
      updateLabBadge();
    });
  }
  if (labSat) {
    labSat.addEventListener('input', function () {
      lab.sat = Number(labSat.value) / 100;
      updateLabBadge();
    });
  }
  document.querySelectorAll('.js-nakaya-preset').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var id = btn.dataset.regime;
      var hit = NAKAYA_REGIMES.find(function (r) { return r.id === id; });
      if (!hit) return;
      lab.temp = hit.temp;
      lab.sat = hit.sat;
      if (labTemp) labTemp.value = String(lab.temp);
      if (labSat) labSat.value = String(Math.round(lab.sat * 100));
      updateLabBadge();
    });
  });

  var labSeedBtn = document.getElementById('lab-seed-btn');
  if (labSeedBtn) {
    labSeedBtn.addEventListener('click', function () {
      lab.seed = (lab.seed * 1664525 + 1013904223) >>> 0;
    });
  }
  var labReleaseBtn = document.getElementById('lab-release-btn');
  if (labReleaseBtn) labReleaseBtn.addEventListener('click', releaseCrystalToGlobe);
  var labSaveBtn = document.getElementById('lab-save-btn');
  if (labSaveBtn) labSaveBtn.addEventListener('click', downloadSnowflakeCard);

  // Canvas pointer & keyboard interactions
  function canvasPos(ev) {
    var rect = canvas.getBoundingClientRect();
    return { x: ev.clientX - rect.left, y: ev.clientY - rect.top };
  }

  canvas.addEventListener('pointerdown', function (ev) {
    var pt = canvasPos(ev);
    if (mode === 'globe') {
      globe.pointerDown = true;
      globe.pointerX = pt.x;
      globe.pointerY = pt.y;
      globe.prevX = pt.x;
      globe.prevY = pt.y;
      spawnFairySparks(pt.x, pt.y, 16);
      if (musicOn) playBell(659.25 + Math.random() * 220, 0.35, 0.06, 0);
    } else if (mode === 'sleigh') {
      if (sleigh.state === 'playing') {
        sleigh.pointerSteerY = pt.y;
        dropPresent();
      }
    } else if (mode === 'lab') {
      lab.seed = (lab.seed * 1664525 + 1013904223) >>> 0;
    }
  });

  canvas.addEventListener('pointermove', function (ev) {
    var pt = canvasPos(ev);
    if (mode === 'globe' && globe.pointerDown) {
      globe.pointerX = pt.x;
      globe.pointerY = pt.y;
    } else if (mode === 'sleigh' && sleigh.state === 'playing' && ev.buttons) {
      sleigh.pointerSteerY = pt.y;
    }
  });

  window.addEventListener('pointerup', function () {
    globe.pointerDown = false;
    sleigh.pointerSteerY = null;
  });

  window.addEventListener('keydown', function (ev) {
    if (mode !== 'sleigh') return;
    if (ev.key === 'ArrowUp' || ev.key === 'w' || ev.key === 'W') {
      ev.preventDefault();
      sleigh.keys.up = true;
    } else if (ev.key === 'ArrowDown' || ev.key === 's' || ev.key === 'S') {
      ev.preventDefault();
      sleigh.keys.down = true;
    } else if (ev.key === ' ') {
      ev.preventDefault();
      if (sleigh.state === 'playing') dropPresent();
      else resetSleighGame();
    }
  });

  window.addEventListener('keyup', function (ev) {
    if (ev.key === 'ArrowUp' || ev.key === 'w' || ev.key === 'W') sleigh.keys.up = false;
    if (ev.key === 'ArrowDown' || ev.key === 's' || ev.key === 'S') sleigh.keys.down = false;
  });

  // --- Main Animation Loop (AI Infrastructure guardrails: 50 ms clamp + visibility pause) ---
  var rafId = null;
  var lastTime = 0;

  function frame(ts) {
    if (document.hidden) {
      rafId = null;
      return;
    }
    if (!lastTime) lastTime = ts;
    var dt = Math.min(0.05, Math.max(0.001, (ts - lastTime) / 1000));
    lastTime = ts;
    var tSec = ts / 1000;

    if (mode === 'globe') {
      updateGlobe(dt, tSec);
      renderGlobe(tSec);
    } else if (mode === 'sleigh') {
      updateSleigh(dt);
      renderSleigh(tSec);
    } else if (mode === 'lab') {
      renderLab(tSec);
    }
    rafId = window.requestAnimationFrame(frame);
  }

  function startLoop() {
    if (rafId === null && !document.hidden) {
      lastTime = 0;
      rafId = window.requestAnimationFrame(frame);
    }
  }

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) {
      stopMusicLoop();
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
        rafId = null;
      }
    } else {
      startLoop();
      if (musicOn) stepMusicBox();
    }
  });

  window.addEventListener('resize', resizeCanvas);

  // Boot
  initGlobePool();
  initSleighSnow();
  resizeCanvas();
  updateLabBadge();
  updateHolidayKpis();
  setMode('globe');
  startLoop();
})();
