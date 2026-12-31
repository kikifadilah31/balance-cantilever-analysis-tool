"""Kartu batas di setiap tab Hasil Analisis: tegangan lentur, principal di web, tendon, dan lendutan beban hidup."""

from __future__ import annotations

from collections.abc import Sequence

from nicegui import ui

from bcat.analysis.limits import Limits, limits, strength
from bcat.analysis.tendon import CLAUSE, WHEN, When, strand_limits
from bcat.project.model import Project, StressChecks
from bcat.segmentation.issues import num
from bcat.ui import components as c
from bcat.ui.state import SESSION

#: Batas tarik selama konstruksi: lentur dan principal, dikali akar f'c.
STRICT, LOOSE = (0.50, 0.29), (0.58, 0.33)
#: Isian yang dipakai lentur dan principal bersama-sama.
_SHARED = ("early_strength", "mature_age")
_DUCTS = ("open_duct", "grouted_duct")
#: Keadaan, pasalnya, dan isian tekan, tarik lentur, serta principalnya.
_FIELDS: tuple[tuple[str, str, str | None, str | None, str | None], ...] = (
    ("Tendon baru ditarik", "5.9.2.3.1", "stressing_compression", "stressing_tension", "stressing_principal"),
    ("Stage lain selama konstruksi, dan kombinasi a–f", "5.12.5.3.3", "construction_compression", "construction_tension",
     "construction_principal"),
    ("Layan, beban tetap", "5.9.2.3.2a", "permanent_compression", None, None),
    ("Layan I", "5.9.2.3.2a", "service_compression", None, None),
    ("Layan III", "5.9.2.3.2b, 5.9.2.3.3", None, "service_tension", "service_principal"))
#: Judul kolom, sebutannya, dan namanya di :class:`~bcat.analysis.limits.Limits`, menurut urutan di _FIELDS.
_COLUMNS = (("Tekan|× f'c", "tekan", "Tekan|MPa"), ("Tarik lentur|× √f'c", "tarik lentur", "Tarik|MPa"),
            ("Principal di web|× √f'c", "principal", "Principal|MPa"))
#: Batas tendon: isiannya, dan pengalinya di material strand.
_STRANDS: tuple[tuple[When, str, str], ...] = (("jacking", "strand_jacking", "fpy"), ("anchor", "strand_anchor", "fpu"),
                                               ("along", "strand_along", "fpu"), ("effective", "strand_service", "fpy"))


def _restore(names: Sequence[str]) -> None:
    """Hanya isian di kartu itu yang kembali ke bawaan."""
    fresh = StressChecks()

    def change(p: Project) -> None:
        for name in names:
            setattr(p.checks, name, getattr(fresh, name))

    def apply() -> None:
        c.attempt(change, "Batas kembali ke nilai bawaan")
    ui.label("Mengganti batas tidak perlu analisis ulang.").classes("teks-bantu")
    c.button("Kembalikan ke bawaan", "restart_alt", apply).mark("batas-bawaan")


# --- beton ----------------------------------------------------------------------------------------------

def _loads_choice() -> None:
    def read(p: Project) -> str:
        now = p.checks.construction_tension, p.checks.construction_principal
        return {STRICT: "ketat", LOOSE: "longgar"}.get(now, "lain")

    def write(p: Project, value: str) -> None:
        if value != "lain":
            p.checks.construction_tension, p.checks.construction_principal = STRICT if value == "ketat" else LOOSE

    c.choice("Batas tarik selama konstruksi", None, {"ketat": "Ketat: lentur 0,50 dan principal 0,29 √f'c",
                                                     "longgar": "Longgar: lentur 0,58 dan principal 0,33 √f'c", "lain": "Menurut isian"},
             read=read, write=write).classes("w-96 max-w-full").mark("batas-tarik")
    ui.label("Yang longgar berlaku bila \"Other Loads\" di Tabel 5.12.5.3.3-1 ikut. Buku acuan mengartikannya sebagai A dan AI, yang "
             "tidak ada di kombinasi a–f, jadi bawaannya yang ketat. Teks AASHTO juga menyebut rangkak, susut, dan suhu.").classes("teks-bantu")


def _limits_now(columns: Sequence[int]) -> None:
    checks, fc = SESSION.project.checks, SESSION.project.materials.box.fc
    young = strength(checks, fc, 0) if checks.mature_age > 0 else fc
    rows: list[tuple[str, Limits]] = [
        (f"Tendon baru ditarik, f'c {num(young)} MPa", limits(checks, "stressing", young)),
        (f"Konstruksi, f'c {num(young)} MPa", limits(checks, "construction", young)),
        (f"Konstruksi sesudah {num(checks.mature_age)} hari, f'c {num(fc)} MPa", limits(checks, "construction", fc)),
        (f"Layan, beban tetap, f'c {num(fc)} MPa", limits(checks, "permanent", fc)),
        ("Layan I, bila φw = 1", limits(checks, "service1", fc)),
        ("Layan III", limits(checks, "service3", fc))]
    c.plain_table(["Batasnya sekarang", *(_COLUMNS[k][2] for k in columns)],
                  [(title, *(c.show(now[k]) for k in columns)) for title, now in rows if any(now[k] is not None for k in columns)]).mark("batas-sekarang")


def concrete(web: bool) -> None:
    """``web``: principal di web; selain itu tegangan lentur."""
    columns, other = ((2,), "Tegangan lentur") if web else ((0, 1), "Principal stress web")
    shown = [(title, clause, [names[k] for k in columns]) for title, clause, *names in _FIELDS]
    shown = [row for row in shown if any(row[2])]
    with c.card("Batas principal di web" if web else "Batas tegangan lentur", "rule", "AASHTO LRFD 2020 dalam MPa. "
                + ("Dikali √f'c." if web else "Tekan dikali f'c, tarik dikali √f'c.")):
        _loads_choice()
        with c.table(["Keadaan", "<Pasal", *(_COLUMNS[k][0] for k in columns)], left=1):
            for title, clause, names in shown:
                with ui.element("tr"):
                    with c.cell("kiri kalimat"):
                        ui.label(title)
                    with c.cell("kiri"):
                        ui.label(clause)
                    for k, name in zip(columns, names):
                        with c.cell():
                            if name:
                                c.number(path=f"checks.{name}", hint=f"Koefisien {_COLUMNS[k][1]}, {title}")
                            else:
                                ui.label("-")
        with c.fields(190):
            if not web:
                c.number("Tarik layan terbesar", "checks.service_tension_max", unit="MPa")
            c.number("f'c muda / f'c", "checks.early_strength", hint="Kuat tekan sebelum umur di sebelahnya, saat tendon ditarik")
            c.number("f'c penuh sejak umur", "checks.mature_age", unit="hari")
        ui.label(f"Pilihan ketat atau longgar, f'c muda, dan umur f'c penuh juga dipakai di tab {other}; keduanya berubah bersama.").classes(
            "teks-bantu").mark("batas-bersama")
        if web:
            c.section_title("Tebal web yang hilang karena ducting")
            with c.fields(190):
                c.number("Sebelum grouting", "checks.open_duct", unit="× ⌀", hint="Bagian diameter ducting, AASHTO 5.7.2.1")
                c.number("Sesudah grouting", "checks.grouted_duct", unit="× ⌀", hint="Bagian diameter ducting, AASHTO 5.7.2.1")
        c.live(lambda: _limits_now(columns))
        _restore([*(name for _, _, names in shown for name in names if name), *_SHARED, *(_DUCTS if web else ("service_tension_max",))])


# --- tendon dan lendutan ------------------------------------------------------------------------------------

def strands() -> None:
    def now(when: When) -> str:
        strand = SESSION.project.materials.strand
        return c.show(strand_limits(SESSION.project.checks, strand.fpu, strand.fpy)[when], 0)

    with c.card("Batas tegangan tendon", "rule", "AASHTO LRFD 2020 dalam MPa."):
        with c.table(["Keadaan tendon", "<Pasal", "Koefisien", "<Dikali", "Batas|MPa"], left=1):
            for when, name, base in _STRANDS:
                with ui.element("tr"):
                    with c.cell("kiri kalimat"):
                        ui.label(WHEN[when])
                    with c.cell("kiri"):
                        ui.label(CLAUSE)
                    with c.cell():
                        c.number(path=f"checks.{name}", hint=f"Koefisien tendon, {WHEN[when]}")
                    with c.cell("kiri"):
                        c.rich("f_py" if base == "fpy" else "f_pu")
                    with c.cell():
                        c.live_label(lambda when=when: now(when))
        _restore([name for _, name, _ in _STRANDS])


def deflection() -> None:
    with c.card("Batas lendutan beban hidup", "rule", "Bentang L di antara titik belok dibagi angka ini."):
        with c.fields(190):
            c.number("Batas L dibagi", "checks.live_deflection", hint="800 tanpa trotoar, 1000 dengan trotoar")
        ui.label("AASHTO LRFD 2020 Ps. 2.5.2.6.2 dan Pedoman 13/P/BM/2025 Ps. 5.4.2.3: 800 untuk beban kendaraan, 1000 bila ada trotoar.").classes(
            "teks-bantu")
        _restore(["live_deflection"])
