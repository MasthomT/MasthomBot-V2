/* Cartes du TCG Fel-X — rendu partagé (admin du bot + page Cartes de fel-x.icu).
   TCG.render(card, { width }) → élément DOM ; TCG.tilt(el) → inclinaison + reflets qui suivent la souris / le doigt. */
(function () {
  const RAR = {
    base:       { name: 'Base' },
    commune:    { name: 'Commune' },
    rare:       { name: 'Rare' },
    epique:     { name: 'Épique' },
    legendaire: { name: 'Légendaire' },
    mythique:   { name: 'Mythique' },
    unique:     { name: '1 of 1' },
  };
  const TYPES = { viewer: 'Viewer', moderateur: 'Modérateur', clip: 'Clip', clipper: 'Clipper', categorie: 'Catégorie', streamer: 'Streamer', emote: 'Emote', commande: 'Commande', record: 'Record', felix: 'Félix', masthou: 'Masthou', champion: 'Champion', citation: 'Citation', moment: 'Moment' };
  // fichiers servis par le bot (/static/…) : sur fel-x.icu il faut l'adresse du bot, prise sur ce script
  const BASE = (() => { try { return new URL(document.currentScript.src).origin; } catch (e) { return ''; } })();
  // une forme de gemme par rareté
  const GEM = {
    base: '<circle cx="12" cy="12" r="6.5"/>',
    commune: '<path d="M12 4.5 L20 18.5 H4 Z"/>',
    rare: '<path d="M12 3 L20 12 L12 21 L4 12 Z"/>',
    epique: '<path d="M12 3 L19.8 7.5 V16.5 L12 21 L4.2 16.5 V7.5 Z"/>',
    legendaire: '<path d="M12 2.8 L14.6 9 L21.2 9.4 L16.1 13.6 L17.8 20.2 L12 16.6 L6.2 20.2 L7.9 13.6 L2.8 9.4 L9.4 9 Z"/>',
    mythique: '<path d="M12 2 L13.9 7.4 L19.1 4.9 L16.6 10.1 L22 12 L16.6 13.9 L19.1 19.1 L13.9 16.6 L12 22 L10.1 16.6 L4.9 19.1 L7.4 13.9 L2 12 L7.4 10.1 L4.9 4.9 L10.1 7.4 Z"/>',
    unique: '<path d="M3.5 18 L5 7.5 L9.2 11.5 L12 5 L14.8 11.5 L19 7.5 L20.5 18 Z"/>',
  };
  const PH = {   // illustration de secours si la carte n'a pas d'image
    viewer: '<circle cx="12" cy="8.5" r="4.2"/><path d="M4 21 Q4 13.5 12 13.5 Q20 13.5 20 21 Z"/>',
    moderateur: '<path d="M12 2.5 L20 5.5 V11.5 C20 16.5 16.5 20 12 21.5 C7.5 20 4 16.5 4 11.5 V5.5 Z"/><path d="M8.5 12 L11 14.5 L15.8 9.5" fill="none" stroke="#0c0d16" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    clip: '<rect x="2.5" y="5" width="19" height="14" rx="3"/><path d="M10 9 L15.5 12 L10 15 Z" fill="#0c0d16"/>',
    clipper: '<circle cx="7" cy="17" r="3.2" fill="none" stroke="#fff" stroke-width="2"/><circle cx="17" cy="17" r="3.2" fill="none" stroke="#fff" stroke-width="2"/><path d="M9 14.5 L19 3 M15 14.5 L5 3" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
    categorie: '<path d="M7 7.5 H17 C19.8 7.5 21.5 10.5 21.5 14.5 C21.5 17.5 20 19 18.5 19 C17 19 16.2 17.5 15 16 H9 C7.8 17.5 7 19 5.5 19 C4 19 2.5 17.5 2.5 14.5 C2.5 10.5 4.2 7.5 7 7.5 Z"/><path d="M7.5 10.5 V14 M5.75 12.25 H9.25" stroke="#0c0d16" stroke-width="1.6" stroke-linecap="round"/><circle cx="16" cy="11.5" r="1.1" fill="#0c0d16"/><circle cx="17.8" cy="13.6" r="1.1" fill="#0c0d16"/>',
    streamer: '<path d="M3 17 L4.5 7 L9 11.5 L12 4.5 L15 11.5 L19.5 7 L21 17 Z"/><rect x="3" y="18.3" width="18" height="2.4" rx="1"/>',
    emote: '<circle cx="12" cy="12" r="9.5"/><circle cx="8.8" cy="10" r="1.4" fill="#0c0d16"/><circle cx="15.2" cy="10" r="1.4" fill="#0c0d16"/><path d="M7.5 14 Q12 18.5 16.5 14" fill="none" stroke="#0c0d16" stroke-width="1.8" stroke-linecap="round"/>',
    commande: '<path d="M3 9.5 H7 L12.5 5 V19 L7 14.5 H3 Z"/><path d="M16 8.5 Q18.5 12 16 15.5 M18.8 6 Q23 12 18.8 18" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>',
    record: '<path d="M7 3 H17 V9 A5 5 0 0 1 7 9 Z"/><path d="M7 5 H3.5 Q3.5 10 7.5 10.5 M17 5 H20.5 Q20.5 10 16.5 10.5" fill="none" stroke="#fff" stroke-width="1.6"/><rect x="10.8" y="13" width="2.4" height="4"/><rect x="7.5" y="17.5" width="9" height="3" rx="1"/>',
    felix: '<path d="M5 3.5 L8.6 8 Q12 6.8 15.4 8 L19 3.5 L19.6 10.5 Q21 12.5 21 15 Q21 21 12 21 Q3 21 3 15 Q3 12.5 4.4 10.5 Z"/><ellipse cx="9" cy="14" rx="1.6" ry="1.9" fill="#9dff7a"/><ellipse cx="15" cy="14" rx="1.6" ry="1.9" fill="#9dff7a"/><ellipse cx="9" cy="14.2" rx=".5" ry="1.3" fill="#0c0d16"/><ellipse cx="15" cy="14.2" rx=".5" ry="1.3" fill="#0c0d16"/>',
    masthou: '<rect x="9" y="2.5" width="6" height="11" rx="3"/><path d="M5.5 11 Q5.5 17 12 17 Q18.5 17 18.5 11" fill="none" stroke="#fff" stroke-width="2"/><rect x="11" y="17" width="2" height="3.5"/><rect x="8" y="20" width="8" height="2" rx="1"/>',
    champion: '<path d="M3 18 L4.5 7.5 L9 11.5 L12 4.5 L15 11.5 L19.5 7.5 L21 18 Z"/><rect x="3" y="19" width="18" height="2.2" rx="1"/>',
    citation: '<path d="M4 17 Q4 9 10 6 L11 7.6 Q8 9.5 8 12 H10.5 V18 H4 Z M13.5 17 Q13.5 9 19.5 6 L20.5 7.6 Q17.5 9.5 17.5 12 H20 V18 H13.5 Z"/>',
    moment: '<path d="M13.5 2 L5 13.5 H11 L9.5 22 L19 9.5 H13 Z"/>',
  };
  // petite icône du badge de type
  const TICON = {
    viewer: '<circle cx="12" cy="8" r="4"/><path d="M4.5 21 Q4.5 13.5 12 13.5 Q19.5 13.5 19.5 21 Z"/>',
    moderateur: '<path d="M12 2.5 L20 5.5 V11.5 C20 16.5 16.5 20 12 21.5 C7.5 20 4 16.5 4 11.5 V5.5 Z"/>',
    clip: '<path d="M7 4.5 L20 12 L7 19.5 Z"/>',
    clipper: '<circle cx="6.5" cy="17.5" r="3.2" fill="none" stroke="currentColor" stroke-width="2.4"/><circle cx="17.5" cy="17.5" r="3.2" fill="none" stroke="currentColor" stroke-width="2.4"/><path d="M8.6 15 L19 3 M15.4 15 L5 3" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
    categorie: '<path d="M7 7.5 H17 C19.8 7.5 21.5 10.5 21.5 14.5 C21.5 17.5 20 19 18.5 19 C17 19 16.2 17.5 15 16 H9 C7.8 17.5 7 19 5.5 19 C4 19 2.5 17.5 2.5 14.5 C2.5 10.5 4.2 7.5 7 7.5 Z"/>',
    streamer: '<path d="M3 17 L4.5 7 L9 11.5 L12 4.5 L15 11.5 L19.5 7 L21 17 Z"/>',
    emote: '<circle cx="12" cy="12" r="9.5"/><circle cx="8.8" cy="10" r="1.5" fill="#0b0d16"/><circle cx="15.2" cy="10" r="1.5" fill="#0b0d16"/><path d="M7.5 14 Q12 18.5 16.5 14" fill="none" stroke="#0b0d16" stroke-width="2" stroke-linecap="round"/>',
    commande: '<path d="M3 9.5 H7 L12.5 5 V19 L7 14.5 H3 Z"/><path d="M16 8.5 Q18.5 12 16 15.5 M18.8 6 Q23 12 18.8 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    record: '<path d="M7 3 H17 V9 A5 5 0 0 1 7 9 Z"/><path d="M7 5 H3.5 Q3.5 10 7.5 10.5 M17 5 H20.5 Q20.5 10 16.5 10.5" fill="none" stroke="currentColor" stroke-width="2"/><rect x="10.8" y="13" width="2.4" height="4"/><rect x="7.5" y="17.5" width="9" height="3" rx="1"/>',
    felix: '<path d="M5 3.5 L8.6 8 Q12 6.8 15.4 8 L19 3.5 L19.6 10.5 Q21 12.5 21 15 Q21 21 12 21 Q3 21 3 15 Q3 12.5 4.4 10.5 Z"/>',
    masthou: '<rect x="9" y="2.5" width="6" height="11" rx="3"/><path d="M5.5 11 Q5.5 17 12 17 Q18.5 17 18.5 11" fill="none" stroke="currentColor" stroke-width="2.4"/><rect x="11" y="17" width="2" height="3.5"/><rect x="8" y="20" width="8" height="2" rx="1"/>',
    champion: '<path d="M3 18 L4.5 7.5 L9 11.5 L12 4.5 L15 11.5 L19.5 7.5 L21 18 Z"/><rect x="3" y="19" width="18" height="2.2" rx="1"/>',
    citation: '<path d="M4 17 Q4 9 10 6 L11 7.6 Q8 9.5 8 12 H10.5 V18 H4 Z M13.5 17 Q13.5 9 19.5 6 L20.5 7.6 Q17.5 9.5 17.5 12 H20 V18 H13.5 Z"/>',
    moment: '<path d="M13.5 2 L5 13.5 H11 L9.5 22 L19 9.5 H13 Z"/>',
  };
  // illustration : chaque type a sa mise en scène pour qu'on ne les confonde pas
  function art(card) {
    const img = url(card.image), av = url(card.avatar), t = card.type;
    const ph = '<div class="pic ph"><svg viewBox="0 0 24 24" fill="#fff">' + (PH[t] || PH.moment) + '</svg></div>';
    if (t === 'clip') {                    // bobine : perforations, ▶ et durée
      const dur = (card.info || []).find(i => /dur/i.test(i[0]));
      return (img ? '<div class="pic" style="background-image:url(' + img + ')"></div>' : ph)
        + '<div class="film t"></div><div class="film b"></div>'
        + '<div class="play"><svg viewBox="0 0 24 24" fill="#fff"><path d="M8 5 L19 12 L8 19 Z"/></svg></div>'
        + (dur ? '<span class="dur">' + esc(dur[1]) + '</span>' : '');
    }
    if (t === 'clipper') {                 // viseur de caméra + le clippeur en grand
      return (img ? '<div class="pic" style="background-image:url(' + img + ')"></div>' : ph)
        + '<div class="shade"></div><div class="vf"></div><span class="rec"><i></i>REC</span>'
        + (av ? '<div class="av big" style="background-image:url(' + av + ')"></div>' : '');
    }
    if (t === 'categorie') {               // jaquette du jeu posée sur son propre fond flouté
      return '<div class="pic id">' + (img ? '<i class="bd" style="background-image:url(' + img + ')"></i>' : '') + '</div>'
        + (img ? '<div class="box" style="background-image:url(' + img + ')"></div>'
               : '<div class="box ph"><svg viewBox="0 0 24 24" fill="#fff">' + PH.categorie + '</svg></div>');
    }
    if (t === 'record') {                  // le chiffre du record en grand, sur l'image assombrie
      const v = (card.info || []).find(i => /record/i.test(i[0]));
      const m = v ? String(v[1]).match(/^([\d\s\u202f.,]+)\s*(.*)$/) : null;
      return '<div class="pic id">' + (img ? '<i class="bd" style="background-image:url(' + img + ')"></i>' : '') + '</div>'
        + '<div class="rec-n">' + (m ? esc(m[1].trim()) + '<small>' + esc(m[2]) + '</small>' : '<svg viewBox="0 0 24 24" fill="currentColor">' + PH.record + '</svg>') + '</div>'
        + (av ? '<div class="av" style="background-image:url(' + av + ')"></div>' : '');
    }
    if (t === 'felix') {                   // illustration pleine, encadrée de pattes
      return (img ? '<div class="pic felix" style="background-image:url(' + img + ')"></div>'
                  : '<div class="pic felix ph"><svg viewBox="0 0 24 24" fill="#111">' + PH.felix + '</svg></div>') + '<i class="paws"></i>';
    }
    if (t === 'emote') {                   // l'emote en grand, posée sur un halo
      return '<div class="pic emo"><i class="ring"></i>' + (img ? '<div class="emote" style="background-image:url(' + img + ')"></div>'
        : '<div class="emote ph"><svg viewBox="0 0 24 24" fill="#fff">' + PH.emote + '</svg></div>') + '</div>';
    }
    if (t === 'commande') {                // table de mixage : égaliseur + bouton ▶ qui joue le son
      const bars = Array.from({ length: 13 }, (_, i) => '<i style="--h:' + (22 + ((i * 37 + (card.title || '').length * 11) % 70)) + '%;--d:' + ((i % 5) * .12).toFixed(2) + 's"></i>').join('');
      return '<div class="pic cmd">' + (img ? '<i class="bd" style="background-image:url(' + img + ')"></i>' : '')
        + '<div class="eq">' + bars + '</div><span class="cmdname">' + esc(card.title) + '</span>'
        + (card.media ? '<button class="snd" type="button" aria-label="Écouter le son"><svg viewBox="0 0 24 24" fill="currentColor"><path class="pl" d="M8 5 L19 12 L8 19 Z"/><path class="st" d="M7 6 H10.5 V18 H7 Z M13.5 6 H17 V18 H13.5 Z"/></svg></button>' : '')
        + '</div>';
    }
    if (t === 'citation') {                // la phrase en grand entre guillemets, l'auteur en médaillon
      const q = String(card.flavor || card.title || '').replace(/^«\s*|\s*»$/g, '');
      return '<div class="pic quote"><i class="qm">«</i><p>' + esc(q.length > 120 ? q.slice(0, 117) + '…' : q) + '</p><i class="qm end">»</i></div>'
        + (img ? '<div class="av" style="background-image:url(' + img + ')"></div>' : '');
    }
    if (t === 'champion') {                // le portrait du champion du moment, couronné, sur des lauriers
      return '<div class="pic id">' + (img ? '<i class="bd" style="background-image:url(' + img + ')"></i>' : '') + '<i class="laurel"></i></div>'
        + (img ? '<div class="portrait" style="background-image:url(' + img + ')"></div>'
               : '<div class="portrait ph"><svg viewBox="0 0 24 24" fill="#fff">' + PH.viewer + '</svg></div>')
        + '<div class="crown"><svg viewBox="0 0 24 24" fill="currentColor">' + TICON.champion + '</svg></div>';
    }
    if (t === 'viewer' || t === 'moderateur') {   // carte d'identité : portrait rond sur fond flouté
      return '<div class="pic id">' + (img ? '<i class="bd" style="background-image:url(' + img + ')"></i>' : '') + '</div>'
        + (img ? '<div class="portrait" style="background-image:url(' + img + ')"></div>'
               : '<div class="portrait ph"><svg viewBox="0 0 24 24" fill="#fff">' + PH[t] + '</svg></div>')
        + (t === 'moderateur' ? '<div class="badge"><svg viewBox="0 0 24 24" fill="currentColor">' + TICON.moderateur + '</svg></div>' : '');
    }
    return (img ? '<div class="pic" style="background-image:url(' + img + ')"></div>' : ph)
      + (av ? '<div class="av" style="background-image:url(' + av + ')"></div>' : '');
  }
  // Full Art : l'illustration remplit toute la carte, sous les textes
  function bleed(card) {
    const img = url(card.image);
    if (card.type === 'emote') {
      return '<div class="tcg-bleed emo">' + (img ? '<i class="bg" style="background-image:url(' + img + ')"></i><i class="big" style="background-image:url(' + img + ')"></i>' : '') + '</div>';
    }
    const hi = img.replace(/-285x380\./, '-570x760.');      // jaquette Twitch en plus grand
    return '<div class="tcg-bleed">' + (img ? '<i class="cover" style="background-image:url(' + hi + ')"></i>' : '') + '</div>';
  }
  const SWORD = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M14.5 17.5 L3 6 V3 H6 L17.5 14.5"/><path d="M13 19 L19 13 M16 16 L20 20 M19 21 L21 19"/></svg>';
  const SHIELD = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 3 L20 6 V12 C20 16.5 16.5 19.8 12 21 C7.5 19.8 4 16.5 4 12 V6 Z"/></svg>';

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const url = (u) => (u && /^(https?:|\/|data:image\/)/.test(u)) ? (u.startsWith('/static/') ? BASE + u : u).replace(/["\\()]/g, encodeURIComponent) : '';
  // un seul son à la fois, sur toutes les cartes de la page
  let playing = null;
  function sound(el, card) {
    const btn = el.querySelector('.snd');
    if (!btn || !card.media) return;
    const src = card.media.startsWith('/static/') ? BASE + encodeURI(card.media) : card.media;
    btn.addEventListener('click', (e) => {
      e.stopPropagation(); e.preventDefault();
      if (playing && playing.el === el) { playing.audio.pause(); return; }
      if (playing) playing.audio.pause();
      const audio = new Audio(src); audio.volume = .6;
      const stop = () => { el.classList.remove('playing'); if (playing && playing.audio === audio) playing = null; };
      audio.addEventListener('pause', stop); audio.addEventListener('ended', stop); audio.addEventListener('error', stop);
      playing = { el, audio }; el.classList.add('playing');
      audio.play().catch(stop);
    });
    btn.addEventListener('pointerdown', (e) => e.stopPropagation());
  }

  // plaque gravée du propriétaire, sous le sceau d'une 1 of 1
  function plaque(card) {
    const d = card.obtained_at ? new Date(card.obtained_at) : null;
    const when = d && !isNaN(d) ? String(d.getDate()).padStart(2, '0') + '.' + String(d.getMonth() + 1).padStart(2, '0') + '.' + d.getFullYear() : '';
    if (card.status === 'avent')        // exclusive du calendrier de l'Avent : n° d'édition au lieu de la date
      return '<span class="tcg-plaque"><b>' + esc(card.owner || 'Édition Noël') + '</b><i>' + (card.serial ? 'N° ' + card.serial + ' · ' : '') + 'Avent ' + aventYear(card) + '</i></span>';
    return card.owner
      ? '<span class="tcg-plaque"><b>' + esc(card.owner) + '</b><i>' + (when ? 'Depuis le ' + when : 'Propriétaire') + '</i></span>'
      : '<span class="tcg-plaque free"><b>Sans maître</b><i>attend son élu</i></span>';
  }

  // ── dos des 1 of 1 : certificat d'authenticité (date de création, lignée des propriétaires) ──
  const fdate = (v) => { const d = v ? new Date(v) : null; return d && !isNaN(d) ? String(d.getDate()).padStart(2, '0') + '.' + String(d.getMonth() + 1).padStart(2, '0') + '.' + d.getFullYear() : '—'; };
  function lineage(owners) {
    // un seul propriétaire à la fois : l'actuel sur la plaque gravée, les précédents en historique (du … au …)
    if (!owners.length) return '<span class="cert-plate none"><small>Propriétaire</small><b>Sans maître</b><i>attend son élu</i></span>';
    const cur = owners[owners.length - 1], past = owners.slice(0, -1).reverse();
    let h = '<span class="cert-plate"><small>Propriétaire</small><b>' + esc(cur.name) + '</b><i>' + (cur.since ? 'depuis le ' + fdate(cur.since) : '&nbsp;') + '</i></span>';
    if (past.length) h += '<div class="cert-past"><h5>Anciens propriétaires</h5>' + past.slice(0, 3).map((o, i) => '<div><b>' + esc(o.name) + '</b><em>'
      + (o.since ? 'du ' + fdate(o.since) + ' ' : '') + 'au ' + fdate(owners[owners.length - 1 - i].since) + '</em></div>').join('')
      + (past.length > 3 ? '<div><b>… et ' + (past.length - 3) + ' autre' + (past.length > 4 ? 's' : '') + '</b><em></em></div>' : '') + '</div>';
    return h;
  }
  // rosace guillochée (façon billet de banque) derrière le médaillon
  let ROSE = '';
  for (let i = 0; i < 36; i++) ROSE += '<ellipse cx="315" cy="250" rx="205" ry="64" transform="rotate(' + (i * 5) + ' 315 250)"/>';
  for (let i = 0; i < 24; i++) ROSE += '<ellipse cx="315" cy="250" rx="150" ry="38" transform="rotate(' + (i * 7.5 + 3) + ' 315 250)"/>';
  const aventYear = (card) => (String(card.ref || '').match(/\d{4}/) || [new Date().getFullYear()])[0];
  function cert(card) {
    defs();
    const first = card.owner ? [{ name: card.owner, since: card.obtained_at }] : [];
    const xm = card.status === 'avent';
    const strip = (xm ? 'FEL-X · CALENDRIER DE L\'AVENT · EXCLUSIVITÉ · ' : 'FEL-X · 1 OF 1 · AUTHENTIQUE · ').repeat(9);
    return '<div class="tcg-cert"><svg class="cert-bg" viewBox="0 0 630 880" preserveAspectRatio="none">'
      + '<defs><path id="certRing" d="M315 250 m-90 0 a90 90 0 1 1 180 0 a90 90 0 1 1 -180 0"/>'
      + '<linearGradient id="certStrip" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6b5424"/><stop offset=".25" stop-color="#f3dc9c"/><stop offset=".5" stop-color="#9fe8ff"/><stop offset=".65" stop-color="#f3dc9c"/><stop offset=".85" stop-color="#ffb3ec"/><stop offset="1" stop-color="#6b5424"/></linearGradient>'
      + '<radialGradient id="certDisc" cx="38%" cy="30%" r="80%"><stop offset="0" stop-color="#fffaf0"/><stop offset=".2" stop-color="#f3dc9c"/><stop offset=".55" stop-color="#c9a24e"/><stop offset="1" stop-color="#6b4f18"/></radialGradient></defs>'
      + '<rect width="630" height="880" rx="42" fill="url(#tcgGold)"/><rect x="13" y="13" width="604" height="854" rx="30" fill="#040405"/>'
      + '<rect x="40" y="40" width="550" height="800" rx="16" fill="none" stroke="url(#tcgGold)" stroke-width="2.4"/>'
      + '<rect x="49" y="49" width="532" height="782" rx="11" fill="none" stroke="#f2d27a" stroke-opacity=".3" stroke-width="1"/>'
      + '<g class="cert-rose" fill="none" stroke="#e6c77d" stroke-opacity=".13" stroke-width="1">' + ROSE + '</g>'
      + '<circle cx="315" cy="250" r="128" fill="url(#tcgGoldGlow)"/>'
      + '<circle cx="315" cy="250" r="112" fill="url(#certDisc)" stroke="#5a4214" stroke-width="2"/>'
      + '<circle cx="315" cy="250" r="104" fill="none" stroke="#fff4d6" stroke-opacity=".6" stroke-width="1.2"/>'
      + '<text font-family="Cinzel, serif" font-size="13" font-weight="800" letter-spacing="3.4" fill="#3a2a0a"><textPath href="#certRing">' + (xm ? '✦ FEL-X ✦ CALENDRIER DE L\'AVENT ✦ ÉDITION NOËL ' + aventYear(card) : '✦ FEL-X ✦ CERTIFICAT D\'ORIGINE ✦ EXEMPLAIRE UNIQUE ✦ 1 OF 1') + '</textPath></text>'
      + '<circle cx="315" cy="250" r="74" fill="#050506" stroke="#3a2a0a" stroke-width="3"/><circle cx="315" cy="250" r="69" fill="none" stroke="#e6c77d" stroke-opacity=".7" stroke-width="1.4"/>'
      + '<g transform="translate(315 258) scale(.6) translate(-250 -231)">' + felixFace('#f2d27a') + '</g>'
      + '<path d="M150 486 H285 M345 486 H480" stroke="url(#tcgGold)" stroke-width="1.6"/><path d="M315 477 L324 486 L315 495 L306 486 Z" fill="url(#tcgGold)"/><circle cx="292" cy="486" r="2.5" fill="#e6c77d"/><circle cx="338" cy="486" r="2.5" fill="#e6c77d"/>'
      + '<rect x="22" y="110" width="9" height="660" rx="3" fill="url(#certStrip)" opacity=".85"/>'
      + '<text transform="translate(29 770) rotate(-90)" font-family="JetBrains Mono, monospace" font-size="6.2" letter-spacing="1" fill="#1a1408" opacity=".75">' + strip + '</text>'
      + '</svg><div class="tcg-lux"></div>'
      + '<div class="cert-in"><div class="cert-head">' + (xm ? 'Certificat de Noël' : 'Certificat d\'authenticité') + '</div>'
      + '<div class="cert-title">' + esc(card.title) + '</div>'
      + '<div class="cert-sub">' + (xm ? 'Exclusivité du calendrier de l\'Avent · case du 24 décembre ' + aventYear(card)
                                       : esc(TYPES[card.type] || card.type || '') + ' · créée le ' + fdate(card.published_at || card.created_at)) + '</div>'
      + '<div class="cert-own cert-lin-body">' + lineage(first) + '</div>'
      + '<div class="cert-sign"><b>Masthou</b><i>Signature du créateur</i></div>'
      + '<div class="cert-foot">' + (xm ? 'N° FX-AVENT-' + aventYear(card) + (card.serial ? '-' + String(card.serial).padStart(3, '0') : '') : 'N° FX-' + String(card.id || 0).padStart(4, '0') + '-1/1') + '</div></div>'
      + '<button class="tcg-flipbtn" type="button" aria-label="Retourner la carte" title="Retourner la carte"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 0 1 13.7-5.6L20 8.7"/><path d="M20 4v4.7h-4.7"/><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15.3"/><path d="M4 20v-4.7h4.7"/></svg></button></div>';
  }
  function flippable(el, card) {
    let loaded = false;
    el.querySelectorAll('.tcg-flipbtn').forEach(b => {
      b.addEventListener('pointerdown', (e) => e.stopPropagation());
      b.addEventListener('click', (e) => {
        e.stopPropagation(); e.preventDefault();
        el.classList.toggle('flipped');
        if (loaded || !(card.copy_id > 0)) return;
        loaded = true;       // la lignée complète (échanges compris) n'est demandée qu'au premier retournement
        fetch(BASE + '/api/tcg/lineage/' + card.copy_id).then(r => r.ok ? r.json() : null).then(j => {
          if (j && j.owners && j.owners.length) el.querySelector('.cert-lin-body').innerHTML = lineage(j.owners);
        }).catch(() => {});
      });
    });
  }

  // flocon (pastille « Exclusive » de la carte du calendrier de l'Avent) et neige qui tombe dessus
  const XMAS_GEM = '<path d="M11 2h2v4.2l2.3-1.6 1.1 1.6L13 8.7V11h2.3l2.5-3.4 1.6 1.1-1.6 2.3H22v2h-4.2l1.6 2.3-1.6 1.1-2.5-3.4H13v2.3l3.4 2.5-1.1 1.6L13 17.8V22h-2v-4.2l-2.3 1.6-1.1-1.6 3.4-2.5V13H8.7l-2.5 3.4-1.6-1.1L6.2 13H2v-2h4.2L4.6 8.7l1.6-1.1L8.7 11H11V8.7L7.6 6.2l1.1-1.6L11 6.2z"/>';
  function snow() {
    let out = '<div class="tcg-embers tcg-snow">';
    for (let i = 0; i < 22; i++) out += '<i style="left:' + (2 + (i * 47) % 96) + '%;--d:' + (6 + (i * 7) % 7) + 's;--dl:-' + ((i * 11) % 12) + 's;--x:' + (((i * 29) % 25) - 12) + 'px;--s:' + (2 + (i % 4)) + 'px"></i>';
    return out + '</div>';
  }

  // braises d'or qui montent du bas des 1 of 1 (animées seulement en grand)
  function embers() {
    let out = '<div class="tcg-embers">';
    for (let i = 0; i < 16; i++) out += '<i style="left:' + (4 + (i * 61) % 92) + '%;--d:' + (5 + (i * 7) % 6) + 's;--dl:-' + ((i * 13) % 9) + 's;--x:' + (((i * 37) % 21) - 10) + 'px;--s:' + (2 + (i % 3)) + 'px"></i>';
    return out + '</div>';
  }

  function render(card, opts) {
    opts = opts || {};
    const r = RAR[card.rarity] ? card.rarity : 'base';
    const el = document.createElement('div');
    const fa = card.variant === 'fullart' || r === 'unique';     // une 1 of 1 est toujours en full art
    const xm = card.status === 'avent';     // exclusive du calendrier de l'Avent : habillage 1 of 1 version Noël
    el.className = 'tcg r-' + r + ' t-' + (TYPES[card.type] ? card.type : 'moment') + (opts.locked ? ' locked' : '') + (card.foil ? ' foil' : '') + (fa ? ' fullart' : '') + (xm ? ' avent' : '');
    if (opts.width) el.style.setProperty('--w', opts.width + 'px');
    if ((opts.width || 270) >= 260) el.classList.add('big');      // carte en grand : le cadre des Mythiques / 1 of 1 tourne (fixe dans les grilles)
    const max = card.copies || 0;
    const ser = card.serial ? (max === 1 ? '1 / 1' : '#' + card.serial + ' / ' + max) : (max === 1 ? 'Unique' : max + ' ex.');
    // numéros spéciaux : le tout premier et le tout dernier exemplaire d'une carte
    const special = max > 1 && card.serial ? (card.serial === 1 ? 'N° 1' : card.serial === max ? 'Dernier' : '') : '';
    if (special) el.classList.add('special');
    const info = (card.info || []).slice(0, 2).map(i => '<div><span>' + esc(i[0]) + '</span><b>' + esc(i[1]) + '</b></div>').join('');
    el.innerHTML = '<div class="tcg-face"><div class="tcg-in">' + (fa ? bleed(card) : '')
      + '<div class="tcg-top"><span class="tcg-type"><svg viewBox="0 0 24 24" fill="currentColor">' + (TICON[card.type] || TICON.moment) + '</svg>' + esc(TYPES[card.type] || card.type) + '</span>'
      + '<span class="tcg-rar"><svg viewBox="0 0 24 24" fill="currentColor">' + (xm ? XMAS_GEM : GEM[r]) + '</svg>' + (xm ? 'Exclusive' : RAR[r].name) + '</span></div>'
      + '<div class="tcg-title" title="' + esc(card.title) + '">' + esc(card.title) + '</div>'
      + '<div class="tcg-sub">' + (fa ? '<span class="tcg-fa">Full Art</span>' : '') + esc(card.subtitle) + '</div>'
      + '<div class="tcg-art">' + (fa ? '' : art(card)) + (card.foil ? '<span class="tcg-fbadge">✦ Brillante</span>' : '') + '</div>'
      + (info ? '<div class="tcg-info">' + info + '</div>' : '')
      + '<div class="tcg-flavor">' + esc(card.flavor).replace(/\n/g, '<br>') + '</div>'
      + (card.link && /^https:\/\//.test(card.link) ? '<a class="tcg-act" href="' + esc(card.link) + '" target="_blank" rel="noopener">' + esc(card.link_label || 'Voir') + '</a>' : '')
      + '<div class="tcg-foot">'
      + '<div class="tcg-stat" style="color:#ff9a6a">' + SWORD + '<div><small>ATTAQUE</small><b style="color:#fff">' + (+card.attack || 0) + '</b></div></div>'
      + (r === 'unique' ? '<div class="tcg-ser">' + (xm ? '<span class="tcg-seal"><b>24</b><i>DÉC.</i></span>' : '<span class="tcg-seal"><b>1</b><i>OF</i><b>1</b></span>') + plaque(card) + '</div>'
         : '<div class="tcg-ser">' + (special ? '<span class="tcg-spec">★ ' + special + '</span>' : '') + esc(ser) + (card.owner ? '<em>' + esc(card.owner) + '</em>' : '') + '</div>')
      + '<div class="tcg-stat def" style="color:#7ec8ff"><div><small>DÉFENSE</small><b style="color:#fff">' + (+card.defense || 0) + '</b></div>' + SHIELD + '</div>'
      + '</div>'
      + (r === 'unique' && card.signature ? '<div class="tcg-sig">' + esc(card.signature) + '</div>' : '')
      + (r === 'unique' ? '<div class="tcg-autog">Masthou</div>' : '')      // 1 of 1 : signée à l'or par Masthou
      + '</div>' + (r === 'unique' ? '<i class="tcg-orn tl"></i><i class="tcg-orn tr"></i><i class="tcg-orn bl"></i><i class="tcg-orn br"></i>'
        + '<div class="tcg-lux"></div>' + (xm ? snow() : embers()) + '<button class="tcg-flipbtn" type="button" aria-label="Retourner la carte" title="Retourner la carte"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 0 1 13.7-5.6L20 8.7"/><path d="M20 4v4.7h-4.7"/><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15.3"/><path d="M4 20v-4.7h4.7"/></svg></button>' : '') + '</div>' + (r === 'unique' ? cert(card) : '') + '<div class="tcg-glare"></div><div class="tcg-holo"></div><div class="tcg-spark"></div>' + (card.foil ? '<div class="tcg-foil"></div>' + glitter(card) : '');
    if (opts.tilt !== false) tilt(el);
    sound(el, card);
    if (r === 'unique') flippable(el, card);
    return el;
  }

  // paillettes d'une brillante : des étoiles placées « au hasard », mais toujours au même endroit pour un exemplaire donné
  const GLINT = ['#ffe27a', '#8fe3ff', '#ff9ee6', '#b9ff9e', '#ffffff'];
  function glitter(card) {
    let h = 2166136261;
    for (const ch of String(card.id || card.title || '') + '#' + (card.serial || 0)) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
    const rnd = () => ((h = Math.imul(h ^ (h >>> 15), 2246822507) ^ Math.imul(h ^ (h >>> 13), 3266489909)) >>> 0) / 4294967296;
    let out = '';
    for (let i = 0; i < 22; i++) {
      const big = i < 5;      // quelques grosses étoiles, beaucoup de petites
      out += '<i style="left:' + (6 + rnd() * 88).toFixed(1) + '%;top:' + (5 + rnd() * 90).toFixed(1) + '%;--s:calc(var(--w) * ' + (big ? .085 + rnd() * .04 : .035 + rnd() * .035).toFixed(3)
        + ');--d:' + (2.2 + rnd() * 2.6).toFixed(2) + 's;--dl:-' + (rnd() * 5).toFixed(2) + 's;--g:' + GLINT[i % GLINT.length] + '"></i>';
    }
    return '<div class="tcg-glitter">' + out + '</div>';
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

  // ── Booster Fel-X : sachet en film holographique, Félix (chat noir aux yeux vert clair) assis devant un halo ──
  const KINDS = { booster: 'Booster', xl: 'Booster XL', premium: 'Premium', deluxe: 'Deluxe', ultimate: 'Ultimate', god: 'GOD PACK' };
  const KCOL = { booster: ['#e3e9f2', '#6d7685', '#20242c'], xl: ['#5cb2ff', '#1a4f8f', '#0a1a30'], premium: ['#b88cff', '#4b2a9a', '#170c30'],
                 deluxe: ['#ff9ad8', '#8a2a6a', '#2a0b20'], ultimate: ['#ffd25a', '#8a5a08', '#2a1a04'], god: ['#e6c77d', '#6b5424', '#0b0b0d'] };
  const NS = 'http://www.w3.org/2000/svg';

  // Dégradés partagés, posés une seule fois dans la page (un <defs> dans un élément masqué casse les dégradés).
  function defs() {
    if (document.getElementById('tcg-defs')) return;
    const s = document.createElementNS(NS, 'svg');
    s.id = 'tcg-defs'; s.setAttribute('aria-hidden', 'true');
    s.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
    let kinds = '';
    Object.entries(KCOL).forEach(([k, [c, c2, bg]]) => {
      kinds += '<radialGradient id="tcgHalo-' + k + '"><stop offset="0" stop-color="' + c + '" stop-opacity=".75"/><stop offset=".3" stop-color="' + c + '" stop-opacity=".28"/><stop offset=".7" stop-color="' + c2 + '" stop-opacity=".12"/><stop offset="1" stop-color="' + c2 + '" stop-opacity="0"/></radialGradient>'
        + '<radialGradient id="tcgPackBg-' + k + '" cx="50%" cy="38%" r="75%"><stop offset="0" stop-color="' + bg + '"/><stop offset=".6" stop-color="#07080c"/><stop offset="1" stop-color="#020203"/></radialGradient>';
    });
    s.innerHTML = '<defs>'
      + '<radialGradient id="tcgEye" cx="50%" cy="45%" r="55%"><stop offset="0" stop-color="#f0fff2"/><stop offset=".35" stop-color="#9dffb8"/><stop offset="1" stop-color="#1fae5a"/></radialGradient>'
      + '<linearGradient id="tcgFur" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2c303b"/><stop offset=".55" stop-color="#11131a"/><stop offset="1" stop-color="#050608"/></linearGradient>'
      + '<linearGradient id="tcgGold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff4c9"/><stop offset=".22" stop-color="#ebc469"/><stop offset=".48" stop-color="#8a6114"/><stop offset=".72" stop-color="#f5d986"/><stop offset="1" stop-color="#9c7020"/></linearGradient>'
      + '<radialGradient id="tcgGoldGlow"><stop offset="0" stop-color="#f2d27a" stop-opacity=".45"/><stop offset=".6" stop-color="#f2d27a" stop-opacity=".08"/><stop offset="1" stop-color="#f2d27a" stop-opacity="0"/></radialGradient>'
      + '<radialGradient id="tcgBackBg" cx="50%" cy="46%" r="70%"><stop offset="0" stop-color="#16402c"/><stop offset=".5" stop-color="#0a1711"/><stop offset="1" stop-color="#030505"/></radialGradient>'
      + '<pattern id="tcgGuil" width="30" height="30" patternUnits="userSpaceOnUse"><path d="M15 0 L30 15 L15 30 L0 15 Z" fill="none" stroke="#f2d27a" stroke-opacity=".11" stroke-width="1"/><path d="M15 7 L23 15 L15 23 L7 15 Z" fill="none" stroke="#f2d27a" stroke-opacity=".06" stroke-width="1"/><circle cx="15" cy="15" r="1.5" fill="#f2d27a" fill-opacity=".16"/></pattern>'
      + '<path id="tcgRing" d="M315 410 m-136 0 a136 136 0 1 1 272 0 a136 136 0 1 1 -272 0"/>'
      + kinds + '</defs>';
    (document.body || document.documentElement).appendChild(s);
  }

  // Félix assis, en pied (coordonnées 500 × 800). c = couleur du liseré (couleur du booster).
  const HEAD = '<path d="M178 232 L184 138 L236 192 Q250 188 264 192 L316 138 L322 232 Q330 302 250 324 Q170 302 178 232 Z"';
  function felixFace(c) {
    return HEAD + ' fill="url(#tcgFur)" stroke="' + c + '" stroke-opacity=".9" stroke-width="2.5" stroke-linejoin="round"/>'
      + '<path d="M191 160 L193 206 L225 190 Z M309 160 L307 206 L275 190 Z" fill="#3d2232" opacity=".9"/>'
      + '<ellipse cx="224" cy="252" rx="30" ry="18" fill="#7dffa8" opacity=".16"/><ellipse cx="276" cy="252" rx="30" ry="18" fill="#7dffa8" opacity=".16"/>'
      + '<g class="eye"><path d="M203 252 Q224 227 245 252 Q224 271 203 252 Z" fill="url(#tcgEye)"/><ellipse cx="224" cy="251" rx="3.4" ry="11.5" fill="#04140a"/><circle cx="231" cy="244" r="2.8" fill="#fff"/></g>'
      + '<g class="eye"><path d="M255 252 Q276 227 297 252 Q276 271 255 252 Z" fill="url(#tcgEye)"/><ellipse cx="276" cy="251" rx="3.4" ry="11.5" fill="#04140a"/><circle cx="283" cy="244" r="2.8" fill="#fff"/></g>'
      + '<path d="M244 279 L256 279 L250 286 Z" fill="#ff9fc2"/>'
      + '<path d="M250 286 Q245 294 238 292 M250 286 Q255 294 262 292" stroke="#5a6070" stroke-width="2" fill="none" stroke-linecap="round"/>'
      + '<path d="M213 283 L168 275 M213 291 L170 296 M287 283 L332 275 M287 291 L330 296" stroke="#b3bccd" stroke-opacity=".5" stroke-width="1.3" stroke-linecap="round"/>';
  }
  function felixSitting(c) {
    const st = ' fill="url(#tcgFur)" stroke="' + c + '" stroke-opacity=".8" stroke-width="2.5" stroke-linejoin="round"';
    return '<g class="tcgb-felix">'
      + '<path d="M330 562 C408 564 430 498 399 447 C388 428 366 437 376 456 C396 493 382 540 330 545 Z"' + st + '/>'
      + '<path d="M206 300 C168 360 148 452 160 522 C166 562 192 586 232 590 L272 590 C312 586 338 562 342 522 C352 452 332 360 294 300 Z"' + st + '/>'
      + '<path d="M215 455 C211 500 213 560 219 586 M285 455 C289 500 287 560 281 586" stroke="#000" stroke-opacity=".65" stroke-width="3" fill="none"/>'
      + '<ellipse cx="226" cy="588" rx="23" ry="9" fill="#151820" stroke="' + c + '" stroke-opacity=".55" stroke-width="1.5"/>'
      + '<ellipse cx="274" cy="588" rx="23" ry="9" fill="#151820" stroke="' + c + '" stroke-opacity=".55" stroke-width="1.5"/>'
      + felixFace(c)
      + '<path d="M210 318 Q250 338 290 318" stroke="' + c + '" stroke-width="6" fill="none" stroke-linecap="round"/>'
      + '<circle cx="250" cy="338" r="10" fill="url(#tcgGold)" stroke="#5a3d08" stroke-width="1"/><path d="M250 332 L252 337 L257 338 L252 339 L250 344 L248 339 L243 338 L248 337 Z" fill="#fff8dc"/>'
      + '</g>';
  }
  function sparkle(x, y, r, fill, op, delay) {
    return '<path class="tw" style="animation-delay:' + delay + 's" opacity="' + op + '" fill="' + fill + '" d="M' + x + ' ' + (y - r * 3)
      + ' L' + (x + r * .7) + ' ' + (y - r * .7) + ' L' + (x + r * 3) + ' ' + y + ' L' + (x + r * .7) + ' ' + (y + r * .7) + ' L' + x + ' ' + (y + r * 3)
      + ' L' + (x - r * .7) + ' ' + (y + r * .7) + ' L' + (x - r * 3) + ' ' + y + ' L' + (x - r * .7) + ' ' + (y - r * .7) + ' Z"/>';
  }
  function packArt(k) {
    const c = KCOL[k][0];
    let rays = '', stars = '';
    for (let i = 0; i < 28; i++) { const a = i * Math.PI * 2 / 28, b = a + .05; rays += 'M250 300 L' + (250 + Math.cos(a) * 520).toFixed(1) + ' ' + (300 + Math.sin(a) * 520).toFixed(1) + ' L' + (250 + Math.cos(b) * 520).toFixed(1) + ' ' + (300 + Math.sin(b) * 520).toFixed(1) + ' Z '; }
    for (let i = 0; i < 24; i++) stars += sparkle(Math.round((i * 137.5) % 440 + 30), Math.round((i * 83.7) % 400 + 110), 1.2 + (i % 3) * .9, i % 4 ? '#fff' : c, (.35 + (i % 5) * .13).toFixed(2), ((i % 7) * .5).toFixed(1));
    return '<svg class="tcgb-art" viewBox="0 0 500 800" preserveAspectRatio="xMidYMid slice">'
      + '<rect width="500" height="800" fill="url(#tcgPackBg-' + k + ')"/>'
      + '<g class="tcgb-spin"><path d="' + rays + '" fill="' + c + '" opacity=".07"/></g>'
      + '<circle cx="250" cy="300" r="250" fill="url(#tcgHalo-' + k + ')"/>'
      + '<circle cx="250" cy="300" r="172" fill="none" stroke="' + c + '" stroke-opacity=".6" stroke-width="2"/>'
      + '<circle cx="250" cy="300" r="186" fill="none" stroke="' + c + '" stroke-opacity=".3" stroke-width="1.2" stroke-dasharray="1 8" stroke-linecap="round"/>'
      + stars
      + '<ellipse cx="256" cy="524" rx="108" ry="14" fill="#000" opacity=".6"/>'
      + '<g transform="translate(250 332) scale(.82) translate(-250 -360)">' + felixSitting(c) + '</g></svg>';
  }

  const TEAR_Y = 12;   // hauteur de la déchirure (% du sachet)
  function booster(kind, opts) {
    opts = opts || {};
    defs();
    const k = KINDS[kind] ? kind : 'booster';
    const el = document.createElement('div');
    el.className = 'tcgb k-' + k + (opts.tearable ? ' tearable' : '');
    if (opts.width) el.style.setProperty('--w', opts.width + 'px');
    const body = '<div class="tcgb-body">' + packArt(k)
      + '<div class="tcgb-foil"></div><div class="tcgb-pillow"></div>'
      + '<div class="tcgb-seal top"></div><div class="tcgb-seal bot"></div>'
      + '<div class="tcgb-head">FEL-X <i>✦</i> TCG</div>'
      + '<div class="tcgb-title"><b>FEL-X</b><small>TRADING CARD GAME</small></div>'
      + '<div class="tcgb-kind"><span>' + KINDS[k] + '</span></div>'
      + '<div class="tcgb-foot">' + (k === 'god' ? '5 MYTHIQUES · ÉDITION NOIRE' : '5 CARTES · SAISON 1') + '</div>'
      + '<div class="tcgb-notch l"></div><div class="tcgb-notch r"></div>'
      + '<div class="tcgb-sheen"></div><div class="tcgb-shine"></div></div>';
    let peek = '';
    for (let i = 0; i < 3; i++) peek += '<div class="tcgb-peek" style="--i:' + i + '"></div>';
    el.innerHTML = '<div class="tcgb-pack">'
      + '<div class="tcgb-inside"><div class="tcgb-burst"></div>' + peek + '</div>'
      + '<div class="tcgb-layer main">' + body + '</div>'
      + '<div class="tcgb-layer top">' + body + '</div>'
      + '<svg class="tcgb-fiber" viewBox="0 0 100 100" preserveAspectRatio="none"><path pathLength="100"/></svg>'
      + '<div class="tcgb-guide"></div></div>';
    el.querySelectorAll('.tcgb-peek').forEach(p => p.appendChild(back()));
    // ligne de déchirure irrégulière (différente pour chaque sachet)
    const pts = [];
    for (let i = 0; i <= 40; i++) pts.push([+(i * 2.5).toFixed(2), +(TEAR_Y + (i % 2 ? 1 : -1) * (.25 + Math.random() * .7) + (Math.random() - .5) * .7).toFixed(2)]);
    const edge = pts.slice().reverse().map(p => p[0] + '% ' + p[1] + '%').join(',');
    const main = el.querySelector('.tcgb-layer.main'), top = el.querySelector('.tcgb-layer.top');
    main.style.clipPath = 'polygon(0% 100%,100% 100%,' + edge + ')';
    top.style.clipPath = 'polygon(0% 0%,100% 0%,' + edge + ')';
    el._tear = tearCtl(el, pts);
    if (opts.tilt !== false) tilt(el);
    return el;
  }

  // Contrôle de la déchirure : set(p) suit le doigt (0 → 1), finish() arrache la bande, reset() la recolle.
  // Seule la partie déjà déchirée se soulève (elle pivote au point de déchirure) ; le reste de la bande tient encore.
  function tearCtl(el, pts) {
    const top = el.querySelector('.tcgb-layer.top'), fiber = el.querySelector('.tcgb-fiber path'), pack = el.querySelector('.tcgb-pack');
    let dir = 1, lastFlake = 0, rest = null;
    const yAt = (x) => { const i = Math.min(pts.length - 2, Math.floor(x / 2.5)), t = (x - pts[i][0]) / 2.5; return pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t; };
    const strip = (x0, x1) => {          // bande du haut entre x0 et x1 (%), bord bas déchiré
      const mid = pts.filter(p => p[0] > x0 && p[0] < x1).reverse().map(p => p[0] + '% ' + p[1] + '%');
      return 'polygon(' + [x0 + '% -60%', x1 + '% -60%', x1 + '% ' + yAt(x1).toFixed(2) + '%'].concat(mid, [x0 + '% ' + yAt(x0).toFixed(2) + '%']).join(',') + ')';
    };
    const flake = (x, y, n) => {
      for (let i = 0; i < n; i++) {
        const f = document.createElement('i');
        f.className = 'tcgb-flake' + (Math.random() < .35 ? ' w' : '');
        f.style.left = x + '%'; f.style.top = y + '%';
        f.style.setProperty('--dx', ((Math.random() - .5) * 90 + dir * 25).toFixed(0) + 'px');
        f.style.setProperty('--dy', (-20 - Math.random() * 60).toFixed(0) + 'px');
        f.style.setProperty('--r', (Math.random() * 720 - 360).toFixed(0) + 'deg');
        pack.appendChild(f); setTimeout(() => f.remove(), 950);
      }
    };
    const full = top.style.clipPath;
    return {
      start(d) {
        dir = d;
        const line = (d > 0 ? pts : pts.slice().reverse()).map(p => p[0] + ' ' + p[1]).join(' L');
        fiber.setAttribute('d', 'M' + line);
        if (!rest) { rest = top.cloneNode(true); rest.classList.remove('top'); rest.classList.add('rest'); top.after(rest); }
        el.classList.add('tearing');
        this.set(0);
      },
      set(p) {
        p = Math.max(0, Math.min(1, p));
        const x = dir > 0 ? p * 100 : 100 - p * 100;
        fiber.style.strokeDashoffset = (100 - p * 100).toFixed(1);
        top.style.clipPath = dir > 0 ? strip(0, x) : strip(x, 100);
        if (rest) rest.style.clipPath = dir > 0 ? strip(x, 100) : strip(0, x);
        top.style.transformOrigin = x + '% ' + yAt(x).toFixed(2) + '%';
        top.style.transform = p ? 'rotate(' + (dir * (5 + p * 13)).toFixed(2) + 'deg)' : '';
        if (Math.abs(p - lastFlake) > .07) { lastFlake = p; flake(x, TEAR_Y, 2); }
      },
      finish() {
        fiber.style.strokeDashoffset = 0;
        if (rest) { rest.remove(); rest = null; }
        top.style.clipPath = full;
        top.style.transformOrigin = (dir > 0 ? '100% ' : '0% ') + TEAR_Y + '%';
        el.classList.add('torn'); el.classList.remove('tearing');
        top.style.transform = 'translate(' + (dir * 70) + '%, -170%) rotate(' + (dir * 48) + 'deg)';
        for (let i = 0; i < 6; i++) setTimeout(() => flake(10 + Math.random() * 80, TEAR_Y, 3), i * 40);
      },
      reset() {
        el.classList.remove('tearing'); lastFlake = 0;
        top.classList.add('back'); top.style.transform = ''; fiber.style.strokeDashoffset = 100;
        setTimeout(() => { top.classList.remove('back'); top.style.clipPath = full; if (rest) { rest.remove(); rest = null; } }, 320);
      },
    };
  }

  // Ouverture à la main : glisser le doigt / la souris d'un bord à l'autre du haut du sachet.
  function tearable(el, onOpen) {
    let start = null, done = false;
    const ctl = el._tear;
    const pos = (e) => { const b = el.getBoundingClientRect(); return { x: (e.clientX - b.left) / b.width, y: (e.clientY - b.top) / b.height }; };
    el.addEventListener('pointerdown', (e) => {
      if (done) return;
      const p = pos(e);
      if (p.y > .45) return;                     // on attrape le haut du sachet
      start = p; ctl.start(p.x < .5 ? 1 : -1); el.setPointerCapture(e.pointerId); e.preventDefault();
    });
    el.addEventListener('pointermove', (e) => {
      if (!start || done) return;
      const p = pos(e), d = p.x < start.x ? -1 : 1;
      const prog = ((p.x - start.x) * (start.x < .5 ? 1 : -1)) / .6;
      if (d !== (start.x < .5 ? 1 : -1) && prog <= 0) { ctl.set(0); return; }
      ctl.set(prog);
      if (prog >= 1) { done = true; start = null; ctl.finish(); setTimeout(() => onOpen && onOpen(), 250); }
    });
    const up = () => { if (start && !done) ctl.reset(); start = null; };
    el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
  }
  // Ouverture automatique (écran du live) : la déchirure se fait toute seule en ms millisecondes.
  function autoTear(el, ms, onOpen) {
    const ctl = el._tear, t0 = performance.now(), d = Math.random() < .5 ? 1 : -1;
    ctl.start(d);
    const step = (t) => {
      const p = Math.min(1, (t - t0) / ms);
      ctl.set(1 - Math.pow(1 - p, 2));
      if (p < 1) requestAnimationFrame(step); else { ctl.finish(); setTimeout(() => onOpen && onOpen(), 250); }
    };
    requestAnimationFrame(step);
  }

  const RCOL = { base: '#b4b2a9', commune: '#6fd08c', rare: '#5cb2ff', epique: '#b88cff', legendaire: '#ffd25a', mythique: '#ff5a4e', unique: '#e6c77d' };
  // Dos de carte : cadre doré, ornements d'angle, motif guilloché, médaillon gravé avec Félix.
  function back(width) {
    defs();
    const el = document.createElement('div');
    el.className = 'tcg-back'; if (width) el.style.setProperty('--w', width + 'px');
    const corner = '<path d="M58 138 C58 94 94 58 138 58 M58 108 Q78 84 108 58 M74 160 C92 126 126 92 160 74" stroke="url(#tcgGold)" stroke-width="2.6" fill="none" stroke-linecap="round"/>'
      + '<circle cx="82" cy="82" r="7" fill="url(#tcgGold)"/><path d="M82 62 L85.5 78.5 L102 82 L85.5 85.5 L82 102 L78.5 85.5 L62 82 L78.5 78.5 Z" fill="#fff4c9" opacity=".9"/>';
    let rays = '';
    for (let i = 0; i < 36; i++) { const a = i * Math.PI / 18, b = a + .045; rays += 'M315 410 L' + (315 + Math.cos(a) * 600).toFixed(1) + ' ' + (410 + Math.sin(a) * 600).toFixed(1) + ' L' + (315 + Math.cos(b) * 600).toFixed(1) + ' ' + (410 + Math.sin(b) * 600).toFixed(1) + ' Z '; }
    el.innerHTML = '<svg class="tcg-back-art" viewBox="0 0 630 880" preserveAspectRatio="none">'
      + '<rect width="630" height="880" rx="42" fill="url(#tcgGold)"/>'
      + '<rect x="15" y="15" width="600" height="850" rx="30" fill="#06080a"/>'
      + '<rect x="24" y="24" width="582" height="832" rx="24" fill="url(#tcgBackBg)"/>'
      + '<rect x="24" y="24" width="582" height="832" rx="24" fill="url(#tcgGuil)"/>'
      + '<g class="tcg-back-spin"><path d="' + rays + '" fill="#f2d27a" opacity=".05"/></g>'
      + '<rect x="44" y="44" width="542" height="792" rx="16" fill="none" stroke="url(#tcgGold)" stroke-width="2.2"/>'
      + '<rect x="54" y="54" width="522" height="772" rx="11" fill="none" stroke="#f2d27a" stroke-opacity=".32" stroke-width="1"/>'
      + corner + '<g transform="translate(630 0) scale(-1 1)">' + corner + '</g>'
      + '<g transform="translate(0 880) scale(1 -1)">' + corner + '</g><g transform="translate(630 880) scale(-1 -1)">' + corner + '</g>'
      + '<path d="M200 128 H290 M340 128 H430" stroke="url(#tcgGold)" stroke-width="2" stroke-linecap="round"/><path d="M315 116 L323 128 L315 140 L307 128 Z" fill="url(#tcgGold)"/>'
      + '<circle cx="315" cy="410" r="230" fill="url(#tcgGoldGlow)"/>'
      + '<circle cx="315" cy="410" r="164" fill="#05100a" stroke="url(#tcgGold)" stroke-width="8"/>'
      + '<circle cx="315" cy="410" r="150" fill="none" stroke="#f2d27a" stroke-opacity=".45" stroke-width="1.2"/>'
      + '<text font-size="15.5" font-weight="700" letter-spacing="4.2" fill="#f2d27a"><textPath href="#tcgRing">✦ FEL-X · TRADING CARD GAME ✦ FEL-X · TRADING CARD GAME</textPath></text>'
      + '<circle cx="315" cy="410" r="122" fill="url(#tcgBackBg)" stroke="url(#tcgGold)" stroke-width="3.5"/>'
      + '<g transform="translate(315 416) scale(.86) translate(-250 -232)">' + felixFace('#f2d27a') + '</g>'
      + '<text x="315" y="700" text-anchor="middle" font-size="70" font-weight="800" letter-spacing="12" fill="url(#tcgGold)" stroke="#3a2805" stroke-width="1.2">FEL-X</text>'
      + '<text x="315" y="738" text-anchor="middle" font-size="16" font-weight="700" letter-spacing="9" fill="#f2d27a" opacity=".8">TRADING CARD GAME</text>'
      + '<path d="M230 768 H400" stroke="url(#tcgGold)" stroke-width="1.5" opacity=".7"/>'
      + '</svg><span class="foil"></span><span class="shine"></span>';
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
      if (card.foil || ['epique', 'legendaire', 'mythique', 'unique'].includes(card.rarity)) setTimeout(() => el.classList.add('reveal-glow'), 380);
      setTimeout(() => tilt(el.querySelector('.tcgf-front .tcg')), 800);
    };
    if (card) el.setCard(card);
    return el;
  }

  window.TCG = { render, tilt, booster, tearable, autoTear, back, flipCard, RARITIES: RAR, TYPES, KINDS, RCOL };
})();
