"""Skrip peramban untuk menyimpan dan menyalin gambar di layar; dipasang oleh :mod:`bcat.ui.theme`.

Setiap gambar ada di ``.wadah-gambar`` (:func:`bcat.ui.components.picture`). Skripnya menyusun lembar baru: judul, gambar, lalu
keterangan warna yang ada di bawahnya. Gambar teknik selalu memakai warna terang; grafik dan model 3D seperti yang tampil."""

SAVE_SCRIPT = r"""<script>
(function () {
  if (window.__bcatGambar) return;
  window.__bcatGambar = true;
  const NS = 'http://www.w3.org/2000/svg', FONT = "Roboto, 'Segoe UI', Arial, sans-serif", RAPAT = 3, TEPI = 20;
  const SHAPES = 'path,rect,circle,ellipse,line,polyline,polygon,text,tspan';
  const root = document.documentElement;
  const tell = (data) => emitEvent('bcat-gambar', data);
  const reason = (error) => String(error.message || error).replace(/\.+$/, '');
  const make = (tag, attributes, parent) => {
    const el = document.createElementNS(NS, tag);
    for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
    if (parent) parent.appendChild(el);
    return el;
  };

  // Warna terhitung menjadi heksadesimal dan kepekatan, supaya dibaca juga oleh Word dan Inkscape.
  function solid(value) {
    if (!value || value === 'none') return ['none', 1];
    if (value.startsWith('url(')) return [value.replace(/["']/g, ''), 1];
    const n = (value.replace(/^\w+\((srgb )?/, '').match(/-?[\d.]+(e-?\d+)?/g) || []).map(Number);
    const unit = value.startsWith('color(') ? 255 : 1;
    if (n.length < 3 || n[3] === 0) return ['none', 1];
    const hex = n.slice(0, 3).map((v) => Math.max(0, Math.min(255, Math.round(v * unit))).toString(16).padStart(2, '0')).join('');
    return ['#' + hex, n.length > 3 ? n[3] : 1];
  }

  // Gaya dari CSS ditulis di elemennya sendiri.
  function flatten(svg) {
    const shapes = [...svg.querySelectorAll(SHAPES)].map((el) => {
      const s = getComputedStyle(el);
      return [el, solid(s.fill), solid(s.stroke), Number(s.fillOpacity), Number(s.strokeOpacity), parseFloat(s.strokeWidth), s.strokeLinejoin,
              s.paintOrder.startsWith('stroke')];
    });
    for (const [el, [fill, a], [stroke, b], fa, sa, width, join, halo] of shapes) {
      for (const name of ['fill', 'fill-opacity', 'stroke', 'stroke-opacity', 'stroke-width', 'stroke-linejoin']) el.removeAttribute(name);
      el.setAttribute('fill', fill);
      if (a * fa < 1) el.setAttribute('fill-opacity', a * fa);
      let line = el;
      if (stroke !== 'none' && halo) {            // garis di belakang tulisan: tulisan tersendiri, karena Word menggambarnya di depan
        line = el.cloneNode(true);
        el.before(line);
        line.setAttribute('fill', stroke);
      }
      if (stroke !== 'none') {
        line.setAttribute('stroke', stroke);
        line.setAttribute('stroke-width', width);
        if (join !== 'miter') line.setAttribute('stroke-linejoin', join);
        if (b * sa < 1) line.setAttribute('stroke-opacity', b * sa);
      } else if (fill === 'none' && !el.closest('clipPath')) el.remove();
    }
    for (const el of [svg, ...svg.querySelectorAll('*')]) {
      if (/^(g|svg)$/.test(el.tagName)) for (const name of ['fill', 'stroke', 'stroke-width']) el.removeAttribute(name);
      for (const name of ['style', 'class', 'pointer-events', 'role']) el.removeAttribute(name);
      for (const name of Object.keys(el.dataset)) delete el.dataset[name];
    }
    return svg;
  }

  // Keterangan warna di bawah gambar, sampai judul atau gambar berikutnya.
  function legends(box) {
    const found = [];
    for (let el = (box.closest('.gambar-lebar') || box).nextElementSibling; el; el = el.nextElementSibling) {
      if (el.matches('.wadah-gambar, .judul-bagian') || el.querySelector('.wadah-gambar')) break;
      for (const list of el.matches('.keterangan-warna') ? [el] : el.querySelectorAll('.keterangan-warna')) found.push(...list.children);
    }
    return found;
  }

  function swatch(el, sheet, x, y) {
    const s = getComputedStyle(el), lines = s.backgroundImage.match(/(rgba?|color)\([^)]*\)/);
    const edge = solid(s.borderTopColor)[0];
    const box = {x: x + 0.5, y: y - 11.5, width: 13, height: 13, rx: 3};
    make('rect', {...box, fill: lines ? 'none' : solid(s.backgroundColor)[0], stroke: edge}, sheet);
    if (lines) make('path', {d: `M${x + 1},${y - 3}l7,-8M${x + 2},${y + 1}l11,-12M${x + 7},${y + 1}l6,-7`, stroke: solid(lines[0])[0], 'stroke-width': 2}, sheet);
  }

  async function sheetOf(box) {
    const kind = box.dataset.jenis, drawing = kind === 'svg' && box.querySelector('svg');
    const title = box.dataset.judul || (drawing && drawing.getAttribute('aria-label')) || 'Gambar';
    const stage = document.createElement('div');
    stage.className = 'gambar';
    stage.style.cssText = 'position:absolute;left:-99999px;top:0;width:1200px;color:var(--tinta)';
    if (drawing) for (const name of /*WARNA*/[]) stage.style.setProperty(name, getComputedStyle(root).getPropertyValue(name));
    document.body.appendChild(stage);
    try {
      const color = (name) => { stage.style.backgroundColor = `var(${name})`; return solid(getComputedStyle(stage).backgroundColor)[0]; };
      const ink = color('--tinta'), soft = color('--redup'), paper = drawing ? '#ffffff' : color('--permukaan');
      const sheet = make('svg', {xmlns: NS, 'font-family': FONT});
      const back = make('rect', {x: 0, y: 0, fill: paper}, sheet);
      make('title', {}, sheet).textContent = title;
      make('text', {x: TEPI, y: 32, 'font-size': 17, 'font-weight': 600, fill: ink}, sheet).textContent = title;
      let width, height;
      if (drawing) {
        const copy = drawing.cloneNode(true), [left, top, w, h] = drawing.getAttribute('viewBox').split(/[\s,]+/).map(Number);
        stage.appendChild(copy);
        flatten(copy);
        const place = make('g', {transform: `translate(${TEPI - left},${48 - top})`}, sheet);
        place.append(...copy.childNodes);
        [width, height] = [w, h];
      } else {
        const view = getElement(box.querySelector('.isi-gambar'));
        let data;
        if (kind === 'grafik') {
          [width, height] = [view.chart.getWidth(), view.chart.getHeight()];
          data = view.chart.getDataURL({type: 'png', pixelRatio: RAPAT, backgroundColor: paper});
        } else {
          const r = view.renderer, before = r.getPixelRatio();
          [width, height] = [r.domElement.clientWidth, r.domElement.clientHeight];
          r.setPixelRatio(RAPAT);
          r.render(view.scene, view.camera);      // isi kanvas WebGL hanya terbaca tepat sesudah digambar
          data = r.domElement.toDataURL('image/png');
          r.setPixelRatio(before);
          r.render(view.scene, view.camera);
        }
        make('image', {x: TEPI, y: 48, width, height, href: data}, sheet);
      }
      const ruler = document.createElement('canvas').getContext('2d');
      ruler.font = `12.5px ${FONT}`;
      let x = TEPI, y = 48 + height + 24;
      const items = legends(box);
      for (const item of items) {
        const copy = item.cloneNode(true), text = item.textContent.trim(), symbol = item.querySelector('svg');
        stage.appendChild(copy);
        const mark = symbol ? 38 : 20, room = mark + ruler.measureText(text).width;
        if (x > TEPI && x + room > TEPI + width) [x, y] = [TEPI, y + 24];
        if (symbol) make('g', {transform: `translate(${x},${y - 17})`}, sheet).append(...flatten(copy.querySelector('svg')).childNodes);
        else swatch(copy.firstElementChild, sheet, x, y);
        make('text', {x: x + mark, y, 'font-size': 12.5, fill: soft}, sheet).textContent = text;
        x += room + 20;
      }
      const all = [width + 2 * TEPI, (items.length ? y : 48 + height) + 18].map(Math.ceil);
      for (const el of [back, sheet]) { el.setAttribute('width', all[0]); el.setAttribute('height', all[1]); }
      sheet.setAttribute('viewBox', `0 0 ${all[0]} ${all[1]}`);
      return {sheet, title, width: all[0], height: all[1]};
    } finally {
      stage.remove();
    }
  }

  const words = (sheet) => new XMLSerializer().serializeToString(sheet);

  async function png({sheet, width, height}) {
    const large = sheet.cloneNode(true);
    large.setAttribute('width', width * RAPAT);
    large.setAttribute('height', height * RAPAT);
    const url = URL.createObjectURL(new Blob([words(large)], {type: 'image/svg+xml'}));
    try {
      const image = new Image();
      image.src = url;
      await image.decode();
      const canvas = document.createElement('canvas');
      [canvas.width, canvas.height] = [width * RAPAT, height * RAPAT];
      canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
      return await new Promise((done, fail) => canvas.toBlob((b) => (b ? done(b) : fail(new Error('gambarnya terlalu besar'))), 'image/png'));
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  async function save(box, type) {
    try {
      const found = await sheetOf(box);
      const body = type === 'svg' ? new Blob([words(found.sheet)], {type: 'image/svg+xml'}) : await png(found);
      const answer = await fetch('/gambar', {method: 'POST', body});
      if (!answer.ok) throw new Error(`jawaban server ${answer.status}`);
      const name = (box.dataset.berkas || found.title).replace(/[^\p{L}\p{N}]+/gu, '_').replace(/^_+|_+$/g, '').slice(0, 80);
      tell({kunci: await answer.json(), nama: `${name}.${type}`});
    } catch (error) {
      tell({gagal: `Gambar gagal disimpan: ${reason(error)}.`});
    }
  }

  async function copy(box) {
    try {                                         // ditulis sebelum gambarnya selesai, supaya masih dihitung sebagai klik
      await navigator.clipboard.write([new ClipboardItem({'image/png': sheetOf(box).then(png)})]);
      tell({pesan: 'Gambar disalin'});
    } catch (error) {
      tell({gagal: `Gambar gagal disalin: ${reason(error)}. Pakai PNG.`});
    }
  }

  let menu = null, opener = null;
  function close(focus) {
    if (!menu) return;
    menu.remove();
    menu = null;
    opener.setAttribute('aria-expanded', 'false');
    if (focus) opener.focus();
  }
  function open(button) {
    const box = button.closest('.wadah-gambar'), drawing = box.dataset.jenis === 'svg';
    opener = button;
    button.setAttribute('aria-expanded', 'true');
    menu = document.createElement('div');
    menu.className = 'menu-gambar';
    menu.setAttribute('role', 'menu');
    for (const [name, about, act] of [['PNG', 'untuk laporan', () => save(box, 'png')],
                                      ...(drawing ? [['SVG', 'bisa diperbesar dan diubah', () => save(box, 'svg')]] : []),
                                      ['Salin', 'langsung ditempel', () => copy(box)]]) {
      const item = document.createElement('button');
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.append(Object.assign(document.createElement('b'), {textContent: name}), Object.assign(document.createElement('span'), {textContent: about}));
      item.addEventListener('click', () => { act(); close(true); });
      menu.appendChild(item);
    }
    document.body.appendChild(menu);
    const at = button.getBoundingClientRect();
    menu.style.left = Math.max(8, at.right - menu.offsetWidth) + 'px';
    menu.style.top = Math.min(at.bottom + 4, window.innerHeight - menu.offsetHeight - 8) + 'px';
    menu.firstElementChild.focus();
  }
  document.addEventListener('click', (ev) => {
    const button = ev.target.closest && ev.target.closest('.simpan-gambar');
    const again = button && menu && button === opener;
    if (menu && !menu.contains(ev.target)) close(false);
    if (button && !again) open(button);
  });
  document.addEventListener('keydown', (ev) => {
    if (!menu) return;
    const step = {ArrowDown: 1, ArrowUp: -1}[ev.key], items = [...menu.children];
    if (ev.key === 'Escape' || ev.key === 'Tab') close(ev.key === 'Escape');
    else if (step) {
      ev.preventDefault();
      items[(items.indexOf(document.activeElement) + step + items.length) % items.length].focus();
    }
  });
  window.addEventListener('scroll', () => close(false), {passive: true, capture: true});
  window.addEventListener('resize', () => close(false));
})();
</script>"""
