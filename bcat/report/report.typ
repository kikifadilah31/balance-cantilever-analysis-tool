// Laporan perhitungan bcat. Tata letaknya dari kelas LaTeX ``cga_document`` milik pengguna: sampul, halaman judul, verifikasi,
// riwayat revisi, daftar, lalu bab dan lampiran bernomor dengan kepala dan kaki halaman yang sama.

#let theme = rgb(20, 73, 137)
#let edge = rgb(201, 205, 207)
#let ink = rgb("1c1c1c")
#let faces = ("Lato", "New Computer Modern", "DejaVu Sans")
#let light = ("Lato Light", "Lato", "New Computer Modern", "DejaVu Sans")
#let poster = ("Oswald", "Lato", "DejaVu Sans")

#let u(it) = text(style: "normal", font: faces)[#it]
#let ok = text(fill: rgb("1a7f37"), weight: "bold", font: faces)[OK]
#let not-ok = text(fill: rgb("d1242f"), weight: "bold", font: faces)[NOT OK]
#let bad(it) = text(fill: rgb("d1242f"), weight: "bold")[#it]
#let rule = line(length: 100%, stroke: 0.5pt + edge)

#let label-text(it, color: theme) = text(size: 6.5pt, weight: "bold", fill: color, upper(it))
#let value-text(it, color: theme) = text(font: light, weight: "light", size: 10pt, fill: color, it)
#let cell-of(name, value, color: theme) = stack(spacing: 4.5pt, label-text(name, color: color), value-text(if value == "" { "-" } else { value }, color: color))

// Nomor bab menurut tempatnya: angka, atau huruf di lampiran.
#let in-appendix = state("lampiran", false)
#let chapter-at(loc) = numbering(if in-appendix.at(loc) { "A" } else { "1" }, counter(heading).at(loc).first())
#let numbered(it) = { let loc = it.location(); chapter-at(loc) + "." + str(it.counter.at(loc).first()) }

// ---- kepala dan kaki halaman -----------------------------------------------------------------------------

#let foot(kop) = context {
  set par(leading: 0.4em, justify: false)
  rule
  v(-6pt)
  grid(
    columns: (38%, 10%, 21%, 1fr, auto), inset: (x: 5pt), align: (left + horizon, left + horizon, left + horizon, left + horizon, right + horizon),
    cell-of("Judul", kop.title), cell-of("Versi", kop.version), cell-of("Tanggal", kop.date), cell-of("Kode proyek", kop.number),
    value-text(counter(page).display()),
  )
  v(-6pt)
  rule
}

// Bagian pertama di halaman ini, atau yang masih berlanjut. Kosong di halaman pertama bab.
#let head = context {
  let page = here().page()
  if query(heading.where(level: 1)).any(x => x.location().page() == page) { return }
  let sections = query(heading.where(level: 2))
  let on = sections.find(x => x.location().page() == page)
  if on == none { on = query(selector(heading.where(level: 1)).or(heading.where(level: 2)).before(here())).at(-1, default: none) }
  if on == none { return }
  let loc = on.location()
  let mark = if on.level == 1 { chapter-at(loc) } else { chapter-at(loc) + "." + str(counter(heading).at(loc).at(1)) }
  value-text[#mark. #h(0.3em) #on.body]
  v(-5pt)
  rule
}

// ---- halaman depan ---------------------------------------------------------------------------------------

#let cover(kop) = page(margin: 0pt, header: none, footer: none, {
  if kop.cover != none { place(image(kop.cover, width: 100%, height: 100%, fit: "cover")) }
  place(top, dy: 2cm, block(width: 100%, fill: black.transparentize(49%), inset: (x: 5%, y: 25pt), {
    set par(leading: 0.35em, spacing: 0pt, justify: false)
    set text(font: poster, weight: "light", size: 22pt, fill: white, hyphenate: false)
    text(size: 50pt, weight: 600, upper(kop.title))
    for line in (kop.project, kop.client) { if line != "" { v(18pt); line } }
  }))
  if kop.logo != none {
    place(bottom + left, dx: 10mm, dy: -10mm, block(fill: white, inset: 4mm, image(kop.logo, width: 50mm, height: 22mm, fit: "contain")))
  }
})

#let title-page(kop) = page(header: none, footer: none, align(center, {
  set par(leading: 0.35em, justify: false)
  set text(font: poster, weight: "light", hyphenate: false)
  text(size: 45pt, weight: 600, upper(kop.title))
  v(4pt)
  text(size: 20pt, kop.project)
  if kop.location != "" { v(0pt); text(size: 13pt, kop.location) }
  if kop.client != "" {
    v(26pt)
    text(font: faces, weight: "regular", size: 10pt)[Client]
    v(12pt)
    text(size: 15pt, kop.client)
  }
  v(1fr)
  set text(font: faces, weight: "regular", size: 10pt)
  if kop.engineer != "" [Disiapkan oleh: #kop.engineer]
  v(16pt)
  [Perangkat lunak: #kop.software]
  v(24pt)
  if kop.logo != none { image(kop.logo, width: 60mm, height: 24mm, fit: "contain") }
}))

#let plain-title(it) = { align(right, text(size: 22pt, weight: "bold", fill: theme, it)); v(24pt) }

#let verification(kop) = page(header: none, footer: none, {
  let row(name, value) = { cell-of(name, value, color: black); v(-3pt); rule; v(-3pt) }
  plain-title[Verifikasi Dokumen]
  row("Client", kop.client)
  row("Pekerjaan", kop.project)
  row("Judul dokumen", kop.title)
  row("Nomor dokumen", kop.document)
  row("Versi dan tanggal", (kop.version, kop.date).filter(x => x != "").join(", "))
  v(1fr)
  rule
  for (name, who) in (("Disiapkan oleh", kop.engineer), ("Dicek oleh", kop.checked), ("Disetujui oleh", kop.reviewer)) {
    v(-3pt)
    block(height: 15mm, width: 100%, grid(columns: (1fr, 1fr), cell-of(name, who, color: black), label-text("Tanda tangan :", color: black)))
    v(-3pt)
    rule
  }
})

#let history(kop) = page(header: none, footer: none, {
  plain-title[Riwayat Revisi]
  table(
    columns: (auto, auto, 1fr), column-gutter: 12pt, align: left, inset: (x: 5pt, y: 5pt),
    table.hline(stroke: 0.8pt), [*Revisi*], [*Tanggal*], [*Deskripsi*], table.hline(stroke: 0.5pt),
    ..kop.revisions.flatten(), table.hline(stroke: 0.8pt),
  )
})

// Daftar isi, gambar, atau tabel; judulnya menjadi kepala halaman lanjutannya.
#let listing(title, target, depth: none) = {
  let mark = label("daftar-" + lower(title.split(" ").last()))
  page(header: context {
    if here().page() > locate(mark).page() { value-text(title); v(-5pt); rule }
  }, {
    v(28pt)
    [#block(below: 26pt, text(size: 20pt, weight: "bold", title)) #mark]
    outline(title: none, target: target, depth: depth, indent: 0pt)
  })
}

#let entry-line(indent, wide, number, body, page) = grid(
  columns: (indent, wide, 1fr, auto), align: (left, left, left, right + bottom), column-gutter: (0pt, 0pt, 6pt),
  [], text(fill: theme, number), [#text(fill: theme, body) #box(width: 1fr, text(fill: luma(90), repeat(gap: 3pt)[.]))], page,
)

#let entry(it) = {
  let loc = it.element.location()
  let page = it.page()
  if it.element.func() == figure {
    let first = it.element.counter.at(loc).first() == 1
    block(above: if first { 10pt } else { 4.6pt }, below: 4.6pt, link(loc, entry-line(1em, 4em, numbered(it.element), it.element.caption.body, page)))
  } else if it.level == 1 {
    block(above: 11pt, below: 4.6pt, sticky: true, link(loc, text(weight: "bold", grid(columns: (1.6em, 1fr, auto), text(fill: theme, it.prefix()), text(fill: theme, it.element.body), page))))
  } else {
    let (indent, wide) = if it.level == 2 { (1.6em, 2.5em) } else { (4.1em, 3.4em) }
    block(above: 4.6pt, below: 4.6pt, link(loc, entry-line(indent, wide, it.prefix(), it.element.body, page)))
  }
}

// ---- isi -------------------------------------------------------------------------------------------------

// Kotak keterangan: biru, hijau, kuning, atau merah.
#let tones = (note: rgb("0969da"), tip: rgb("1a7f37"), warning: rgb("9a6700"), important: rgb("d1242f"))
#let info(kind, title, body) = block(
  width: 100%, above: 1.2em, below: 1.4em, fill: tones.at(kind).lighten(92%), stroke: (left: 1mm + tones.at(kind)), radius: (right: 3pt), inset: (left: 4mm, right: 4mm, y: 3mm), {
    block(below: 0.8em, sticky: true, text(weight: "bold", fill: tones.at(kind), title))
    body
  })

// Tabel tiga garis. Garis bawahnya ikut di setiap halaman.
#let grid-table(columns, align, size, heads, cells) = text(size: size, {
  set par(leading: 0.42em, justify: false)
  table(
    columns: columns, align: align,
    table.header(table.hline(stroke: 0.8pt), ..heads.enumerate().map(((k, it)) => table.cell(align: align.at(k).x + bottom, strong(it))), table.hline(stroke: 0.5pt)),
    ..cells,
    table.footer(table.cell(colspan: columns.len(), inset: 0pt, stroke: (top: 0.8pt), [])),
  )
})
#let under(it) = align(left, block(above: 0.7em, below: 1.5em, width: 100%, text(size: 8pt, fill: luma(70))[_Catatan:_ #it]))

// Bab sesudahnya bernomor huruf.
#let appendix(body) = {
  counter(heading).update(0)
  in-appendix.update(true)
  set heading(numbering: (..n) => if n.pos().len() < 4 { numbering("A.1.1", ..n) })
  body
}

#let report(kop, body) = {
  set document(title: kop.title + ", " + kop.project, author: kop.engineer)
  set text(font: faces, size: 10pt, lang: "id", fill: ink)
  set par(leading: 0.55em, spacing: 1.05em, justify: true)
  set list(indent: 0.6em, spacing: 0.75em)
  set table(stroke: none, inset: (x: 5pt, y: 3.2pt))
  show regex("⁴"): super[4]
  show link: set text(fill: theme)
  show ref: set text(fill: theme)

  cover(kop)
  set page(paper: "a4", margin: (x: 2cm, y: 3cm), header: head, header-ascent: 12pt, footer: foot(kop), footer-descent: 14pt)
  title-page(kop)
  verification(kop)
  history(kop)

  set page(numbering: "i")
  counter(page).update(1)
  {
    show outline.entry: entry
    listing("Daftar Isi", heading, depth: 3)
    listing("Daftar Gambar", figure.where(kind: image))
    listing("Daftar Tabel", figure.where(kind: table))
  }
  set page(numbering: "1")
  counter(page).update(1)

  set heading(numbering: (..n) => if n.pos().len() < 4 { numbering("1.1.1", ..n) })
  show heading: set text(hyphenate: false)
  show heading: set par(justify: false)
  show heading.where(level: 1): it => {
    pagebreak(weak: true)
    for kind in (image, table) { counter(figure.where(kind: kind)).update(0) }
    counter(math.equation).update(0)
    v(8mm)
    align(right, {
      set par(leading: 0.35em)
      set text(top-edge: "cap-height", bottom-edge: "baseline", fill: theme)
      block(spacing: 0pt, text(size: 90pt, font: light, weight: "light", chapter-at(it.location())))
      block(above: 26pt, below: 40pt, text(size: 24pt, weight: "bold", it.body))
    })
  }
  show heading.where(level: 2): set text(size: 14pt)
  show heading.where(level: 2): set block(above: 1.6em, below: 0.9em, sticky: true)
  show heading.where(level: 3): set text(size: 12pt)
  show heading.where(level: 3): set block(above: 1.4em, below: 0.8em, sticky: true)
  show selector(heading.where(level: 2)).or(heading.where(level: 3)): it => block({ if it.numbering != none { counter(heading).display(it.numbering); h(1em) }; it.body })

  set figure(gap: 0.8em)
  show figure: set block(above: 1.5em, below: 1.7em)
  show figure.where(kind: table): set figure.caption(position: top)
  show figure.where(kind: table): set block(breakable: true)
  show figure.caption: it => block(sticky: it.kind == table, text(size: 8.5pt, { set par(justify: false); [*#it.supplement #numbered(it):* #it.body] }))
  show ref: it => {
    let to = it.element
    if to != none and to.func() == figure { link(to.location())[#to.supplement #numbered(to)] }
    else if to != none and to.func() == heading {
      let loc = to.location()
      link(loc)[#if in-appendix.at(loc) [Lampiran] else [Bab] #chapter-at(loc)]
    } else { it }
  }

  set math.equation(numbering: n => context [(#chapter-at(here())#box[.]#n)])
  show math.equation: it => { show regex("\d+\.\d+"): n => { show ".": { "," + h(0pt) }; n }; it }
  show math.equation.where(block: true): set block(above: 1em, below: 1.2em)
  body
}
