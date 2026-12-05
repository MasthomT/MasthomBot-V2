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
  const TYPES = { viewer: 'Viewer', clip: 'Clip', clipper: 'Clipper', streamer: 'Streamer', moment: 'Moment' };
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

  window.TCG = { render, tilt, RARITIES: RAR, TYPES };
})();
