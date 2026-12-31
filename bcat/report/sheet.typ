// Lembar hitung box, untuk lampiran laporan atau berkas tersendiri. Dari assets/template.typ kft-calc: kop di setiap halaman, isi berlatar biru muda, dan
// kolom samping untuk pasal serta OK / NOT OK.

#let tab = h(2em)
#let u(it) = text(fill: rgb("0055cc"))[#it]
#let ok = text(fill: rgb("007a1f"))[*OK*]
#let not-ok = text(fill: rgb("d00000"))[*NOT OK*]

// Kolom samping. Letaknya tetap dari tepi kiri isi, juga di dalam daftar atau baris yang menjorok.
#let margin-note(it) = box(width: 0pt, height: 0pt, context {
  let x = here().position().x
  place(left + bottom, dx: 167mm - x, block(width: 33mm, text(size: 9.5pt)[#it]))
})

// Rumus di kiri, pasalnya di kanan.
#let custom-eq(tag, eq) = box(width: 100%, grid(
  columns: (1fr, auto),
  align: (left + horizon, right + horizon),
  [#tab#eq], text(size: 9pt, tag),
))

// Isian kop di satu baris. Yang panjang dikecilkan, lalu dilipat menjadi paling banyak tiga baris.
#let fit(value) = layout(room => {
  let wide = measure(text(size: 9.5pt, value)).width
  let small = calc.max(5.5pt, calc.min(9.5pt, 9.5pt * (room.width / calc.max(wide, 1pt))))
  let share = wide * (small / 9.5pt) / room.width
  let lines = if share > 1.01 { calc.min(3, calc.ceil(1.15 * share)) } else { 1 }
  set text(size: small, top-edge: "ascender", bottom-edge: "descender")
  set par(leading: 0pt, justify: false)
  block(width: 100%, height: if lines > 1 { 1.15 * lines * small } else { auto }, clip: lines > 1, align(top + right, value))
})

#let head(kop) = block(width: 192mm, height: 30mm, fill: rgb("f2f2f2"), stroke: 0.5mm, inset: (x: 4pt, y: 2pt), align(horizon, grid(
  columns: if kop.logo == none { (1fr,) } else { (1fr, 50mm) },
  align: (left + horizon, center + horizon),
  text(size: 9.5pt, table(
    columns: (auto, 1fr, auto, 1fr),
    align: (left + horizon, right + horizon, left + horizon, right + horizon),
    stroke: (x, y) => if x == 2 { (left: 0.5pt) } else { none },
    inset: 3pt,
    [*Client*], fit(kop.client), [*Page*], context [#counter(page).display() / #counter(page).final().at(0)],
    [*Project*], fit(kop.project), [*Date*], fit(kop.date),
    [*Project No*], fit(kop.number), [*Version*], fit(kop.version),
    [*Job*], fit(kop.job), [*Engineer*], fit(kop.engineer),
    [*Checked By*], fit(kop.checked), [*Reviewer*], fit(kop.reviewer),
  )),
  ..if kop.logo != none { (image(kop.logo, width: 44mm, height: 26mm, fit: "contain"),) },
)))

#let sheet(kop, body) = {
  let paper = rgb("e6f2ff")
  set text(size: 10pt, font: ("New Computer Modern", "DejaVu Sans"), fill: rgb("222222"), top-edge: "bounds", bottom-edge: "bounds")
  set page(
    paper: "a4",
    margin: (left: 13mm, right: 48mm, top: 49mm, bottom: 14mm),
    header: none,
    footer: none,
    background: {
      place(top + left, dx: 10mm, dy: 45mm, rect(width: 155mm, height: 242mm, fill: paper, stroke: 0.5mm))
      place(top + left, dx: 165mm, dy: 45mm, rect(width: 37mm, height: 242mm, fill: paper, stroke: 0.5mm))
      place(top + left, dx: 10mm, dy: 10mm, head(kop))
    },
  )
  set par(spacing: 0.95em, leading: 0.68em, justify: false)
  set figure(outlined: false)
  show heading.where(level: 3): set heading(outlined: false)
  show heading.where(level: 2): set text(size: 11.5pt)
  show heading.where(level: 3): set text(size: 10pt)
  show heading: set block(above: 1.5em, below: 0.9em, sticky: true)
  set table(stroke: 0.5pt + luma(150), inset: 3.5pt)
  show table.cell: set par(leading: 0.45em)
  show table.cell: set text(top-edge: "cap-height", bottom-edge: "baseline")
  // Pecahan ukuran penuh di dalam baris.
  show math.equation.where(block: false): it => {
    if it.has("label") and it.label == <penuh> { it } else { [#math.equation(block: false, math.display(it.body))<penuh>] }
  }
  body
}

// Berkas yang hanya berisi lembar hitung, tanpa halaman depan. Potongannya bernomor 1, 2, dan seterusnya.
#let alone(kop, body) = {
  set document(title: "Lembar hitung tulangan box, " + kop.project, author: kop.engineer)
  set text(lang: "id")
  set page(numbering: "1")
  set heading(numbering: (..n) => if n.pos().len() in (2, 3) { numbering("1.1", ..n.pos().slice(1)) + h(0.5em) })
  show regex("⁴"): super[4]
  show figure.caption: it => text(size: 8.5pt)[*#it.supplement #context it.counter.display():* #it.body]
  show math.equation: it => { show regex("\d+\.\d+"): n => { show ".": { "," + h(0pt) }; n }; it }
  body
}
