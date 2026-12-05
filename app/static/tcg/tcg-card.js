/* Cartes du TCG Fel-X — rendu partagé (admin du bot + page Cartes de fel-x.icu).
   TCG.render(card, { width }) → élément DOM ; TCG.tilt(el) → inclinaison + reflets qui suivent la souris / le doigt. */
(function () {
  const RAR = {
    base:       { name: 'Base' },
    commune:    { name: 'Commune' },
    rare:       { name: 'Rare' },
    epique:     { name: 'Épique' },
    legendaire: { name: 'Légendaire' },
    unique:     { name: '1 of 1' },
  };
  const TYPES = { viewer: 'Viewer', moderateur: 'Modérateur', clip: 'Clip', clipper: 'Clipper', streamer: 'Streamer', moment: 'Moment' };
  // une forme de gemme par rareté
  const GEM = {
    base: '<circle cx="12" cy="12" r="6.5"/>',
    commune: '<path d="M12 4.5 L20 18.5 H4 Z"/>',
    rare: '<path d="M12 3 L20 12 L12 21 L4 12 Z"/>',
    epique: '<path d="M12 3 L19.8 7.5 V16.5 L12 21 L4.2 16.5 V7.5 Z"/>',
    legendaire: '<path d="M12 2.8 L14.6 9 L21.2 9.4 L16.1 13.6 L17.8 20.2 L12 16.6 L6.2 20.2 L7.9 13.6 L2.8 9.4 L9.4 9 Z"/>',
    unique: '<path d="M3.5 18 L5 7.5 L9.2 11.5 L12 5 L14.8 11.5 L19 7.5 L20.5 18 Z"/>',
  };
  const PH = {   // illustration de secours si la carte n'a pas d'image
    viewer: '<circle cx="12" cy="8.5" r="4.2"/><path d="M4 21 Q4 13.5 12 13.5 Q20 13.5 20 21 Z"/>',
    moderateur: '<path d="M12 2.5 L20 5.5 V11.5 C20 16.5 16.5 20 12 21.5 C7.5 20 4 16.5 4 11.5 V5.5 Z"/><path d="M8.5 12 L11 14.5 L15.8 9.5" fill="none" stroke="#0c0d16" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    clip: '<rect x="2.5" y="5" width="19" height="14" rx="3"/><path d="M10 9 L15.5 12 L10 15 Z" fill="#0c0d16"/>',
    clipper: '<circle cx="7" cy="17" r="3.2" fill="none" stroke="#fff" stroke-width="2"/><circle cx="17" cy="17" r="3.2" fill="none" stroke="#fff" stroke-width="2"/><path d="M9 14.5 L19 3 M15 14.5 L5 3" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
    streamer: '<path d="M3 17 L4.5 7 L9 11.5 L12 4.5 L15 11.5 L19.5 7 L21 17 Z"/><rect x="3" y="18.3" width="18" height="2.4" rx="1"/>',
    moment: '<path d="M13.5 2 L5 13.5 H11 L9.5 22 L19 9.5 H13 Z"/>',
  };
  const SWORD = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M14.5 17.5 L3 6 V3 H6 L17.5 14.5"/><path d="M13 19 L19 13 M16 16 L20 20 M19 21 L21 19"/></svg>';
  const SHIELD = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 3 L20 6 V12 C20 16.5 16.5 19.8 12 21 C7.5 19.8 4 16.5 4 12 V6 Z"/></svg>';

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const url = (u) => (u && /^(https?:|\/|data:image\/)/.test(u)) ? u.replace(/["\\()]/g, encodeURIComponent) : '';

  function render(card, opts) {
    opts = opts || {};
    const r = RAR[card.rarity] ? card.rarity : 'base';
    const el = document.createElement('div');
    el.className = 'tcg r-' + r + (opts.locked ? ' locked' : '');
    if (opts.width) el.style.setProperty('--w', opts.width + 'px');
    const max = card.copies || 0;
    const ser = card.serial ? (max === 1 ? '1 / 1' : '#' + card.serial + ' / ' + max) : (max === 1 ? 'Unique' : max + ' ex.');
    const info = (card.info || []).slice(0, 2).map(i => '<div><span>' + esc(i[0]) + '</span><b>' + esc(i[1]) + '</b></div>').join('');
    const img = url(card.image);
    el.innerHTML = '<div class="tcg-face"><div class="tcg-in">'
      + '<div class="tcg-top"><span class="tcg-type">' + esc(TYPES[card.type] || card.type) + '</span>'
      + '<span class="tcg-rar"><svg viewBox="0 0 24 24" fill="currentColor">' + GEM[r] + '</svg>' + RAR[r].name + '</span></div>'
      + '<div class="tcg-title" title="' + esc(card.title) + '">' + esc(card.title) + '</div>'
      + '<div class="tcg-sub">' + esc(card.subtitle) + '</div>'
      + '<div class="tcg-art">' + (img ? '<div class="pic" style="background-image:url(' + img + ')"></div>'
                                      : '<div class="pic ph"><svg viewBox="0 0 24 24" fill="#fff">' + (PH[card.type] || PH.moment) + '</svg></div>')
      + (url(card.avatar) ? '<div class="av" style="background-image:url(' + url(card.avatar) + ')"></div>' : '') + '</div>'
      + (info ? '<div class="tcg-info">' + info + '</div>' : '')
      + '<div class="tcg-flavor">' + esc(card.flavor).replace(/\n/g, '<br>') + '</div>'
      + (card.link && /^https:\/\//.test(card.link) ? '<a class="tcg-act" href="' + esc(card.link) + '" target="_blank" rel="noopener">' + esc(card.link_label || 'Voir') + '</a>' : '')
      + '<div class="tcg-foot">'
      + '<div class="tcg-stat" style="color:#ff9a6a">' + SWORD + '<div><small>ATTAQUE</small><b style="color:#fff">' + (+card.attack || 0) + '</b></div></div>'
      + '<div class="tcg-ser">' + esc(ser) + (card.owner ? '<em>' + esc(card.owner) + '</em>' : '') + '</div>'
      + '<div class="tcg-stat def" style="color:#7ec8ff"><div><small>DÉFENSE</small><b style="color:#fff">' + (+card.defense || 0) + '</b></div>' + SHIELD + '</div>'
      + '</div>'
      + (r === 'unique' && card.signature ? '<div class="tcg-sig">' + esc(card.signature) + '</div>' : '')
      + '</div></div><div class="tcg-glare"></div><div class="tcg-holo"></div><div class="tcg-spark"></div>';
    if (opts.tilt !== false) tilt(el);
    return el;
  }

  function tilt(el) {
    const move = (x, y) => {
      const b = el.getBoundingClientRect(), px = (x - b.left) / b.width, py = (y - b.top) / b.height;
      el.classList.add('live');
      el.style.setProperty('--mx', (px * 100) + '%'); el.style.setProperty('--my', (py * 100) + '%');
      el.style.setProperty('--o', Math.min(1, Math.hypot(px - .5, py - .5) * 2).toFixed(2));
      el.style.transform = 'perspective(900px) rotateY(' + ((px - .5) * 26) + 'deg) rotateX(' + ((.5 - py) * 22) + 'deg) scale(1.03)';
    };
    const leave = () => { el.classList.remove('live'); el.style.transform = ''; el.style.setProperty('--o', 0); el.style.setProperty('--mx', '50%'); el.style.setProperty('--my', '50%'); };
    el.addEventListener('pointermove', e => move(e.clientX, e.clientY));
    el.addEventListener('pointerleave', leave);
    el.addEventListener('pointerup', e => { if (e.pointerType !== 'mouse') leave(); });
    return el;
  }

  // ── Booster Fel-X : sachet noir brillant, Félix (chat noir aux yeux verts) au centre ──
  const KINDS = { booster: 'Booster', xl: 'Booster XL', premium: 'Premium', deluxe: 'Deluxe', ultimate: 'Ultimate' };
  const CAT = '<svg class="tcgb-cat" viewBox="0 0 200 170"><defs>'
    + '<radialGradient id="tcgEye" cx="50%" cy="45%" r="55%"><stop offset="0" stop-color="#e8ffe9"/><stop offset=".35" stop-color="#8dffad"/><stop offset="1" stop-color="#1fae5a"/></radialGradient>'
    + '<linearGradient id="tcgFur" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a2d36"/><stop offset="1" stop-color="#07080b"/></linearGradient></defs>'
    + '<path d="M28 18 L70 52 Q100 40 130 52 L172 18 Q182 70 172 104 Q160 150 100 158 Q40 150 28 104 Q18 70 28 18 Z" fill="url(#tcgFur)" stroke="#3a3f4c" stroke-width="1.5"/>'
    + '<path d="M36 30 L62 52 L42 62 Z M164 30 L138 52 L158 62 Z" fill="#3b2230" opacity=".8"/>'
    + '<g class="eye"><path d="M52 92 Q72 70 92 92 Q72 108 52 92 Z" fill="url(#tcgEye)"/><ellipse cx="72" cy="91" rx="3.6" ry="11" fill="#04140a"/><circle cx="78" cy="85" r="2.6" fill="#fff"/></g>'
    + '<g class="eye"><path d="M108 92 Q128 70 148 92 Q128 108 108 92 Z" fill="url(#tcgEye)"/><ellipse cx="128" cy="91" rx="3.6" ry="11" fill="#04140a"/><circle cx="134" cy="85" r="2.6" fill="#fff"/></g>'
    + '<path d="M94 116 L106 116 L100 123 Z" fill="#ff9fc2"/><path d="M100 123 Q94 131 86 128 M100 123 Q106 131 114 128" stroke="#4a4f5c" stroke-width="2" fill="none" stroke-linecap="round"/>'
    + '<path d="M60 118 L22 112 M60 124 L24 128 M140 118 L178 112 M140 124 L176 128" stroke="#9aa3b5" stroke-width="1.2" opacity=".55" stroke-linecap="round"/>'
    + '</svg>';
  function booster(kind, opts) {
    opts = opts || {};
    const k = KINDS[kind] ? kind : 'booster';
    const el = document.createElement('div');
    el.className = 'tcgb k-' + k;
    if (opts.width) el.style.setProperty('--w', opts.width + 'px');
    el.innerHTML = '<div class="tcgb-pack"><div class="tcgb-body"><div class="tcgb-rays"></div><div class="tcgb-frame"></div>' + CAT
      + '<div class="tcgb-logo"><b>FEL-X</b><small>TRADING CARD GAME</small></div>'
      + '<div class="tcgb-count">5 CARTES</div><div class="tcgb-kind">' + KINDS[k] + '</div>'
      + '<div class="tcgb-sheen"></div><div class="tcgb-shine"></div>'
      + (opts.tearable ? '<div class="tcgb-tear"></div><div class="tcgb-cut"></div>' : '') + '</div></div>';
    if (opts.tilt !== false) tilt(el);
    return el;
  }

  // Ouverture : glisser le doigt / la souris le long de la ligne de découpe (en haut du sachet)
  function tearable(el, onOpen) {
    let start = null, best = 0, done = false;
    const cut = el.querySelector('.tcgb-cut');
    const pos = (e) => { const b = el.getBoundingClientRect(); return { x: (e.clientX - b.left) / b.width, y: (e.clientY - b.top) / b.height }; };
    el.addEventListener('pointerdown', (e) => { if (done) return; start = pos(e); best = 0; el.setPointerCapture(e.pointerId); });
    el.addEventListener('pointermove', (e) => {
      if (!start || done) return;
      const p = pos(e), d = Math.abs(p.x - start.x);
      best = Math.max(best, d);
      if (cut) { cut.style.left = (Math.min(start.x, p.x) * 100) + '%'; cut.style.width = (best * 100) + '%'; }
      if (best > .62) { done = true; el.classList.add('shake'); if (cut) cut.style.cssText += ';left:0;width:100%'; setTimeout(() => onOpen && onOpen(), 380); }
    });
    const up = () => { if (!done && cut) { cut.style.width = '0'; } start = null; };
    el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
  }

  const RCOL = { base: '#b4b2a9', commune: '#6fd08c', rare: '#5cb2ff', epique: '#b88cff', legendaire: '#ffd25a', unique: '#ff8ad8' };
  function back(width) {
    const el = document.createElement('div');
    el.className = 'tcg-back'; if (width) el.style.setProperty('--w', width + 'px');
    el.innerHTML = '<div>' + CAT.replace('class="tcgb-cat"', '') + '<b>FEL-X</b><span class="shine"></span></div>';
    return el;
  }
  // Carte face cachée qui se retourne : card = carte à montrer (ou null tant qu'elle n'est pas connue)
  function flipCard(card, opts) {
    opts = opts || {};
    const w = opts.width || 230;
    const el = document.createElement('div');
    el.className = 'tcgf'; el.style.setProperty('--w', w + 'px');
    el.innerHTML = '<div class="tcgf-in"><div class="tcgf-back"></div><div class="tcgf-front"></div></div>';
    el.querySelector('.tcgf-back').appendChild(back(w));
    el.setCard = (c) => { card = c; const f = el.querySelector('.tcgf-front'); f.innerHTML = ''; f.appendChild(render(c, { width: w, tilt: false })); };
    el.flip = () => {
      if (!card || el.classList.contains('flipped')) return;
      el.style.setProperty('--rc', RCOL[card.rarity] || '#fff');
      el.classList.add('flipped');
      if (['epique', 'legendaire', 'unique'].includes(card.rarity)) setTimeout(() => el.classList.add('reveal-glow'), 380);
      setTimeout(() => tilt(el.querySelector('.tcgf-front .tcg')), 800);
    };
    if (card) el.setCard(card);
    return el;
  }

  window.TCG = { render, tilt, booster, tearable, back, flipCard, RARITIES: RAR, TYPES, KINDS, RCOL };
})();
