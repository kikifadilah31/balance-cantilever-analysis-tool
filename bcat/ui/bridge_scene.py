"""Model 3D jembatan di peramban; setiap ruas, pier, dan tendon bisa ditampilkan menurut stage-nya."""

from __future__ import annotations

import base64
import math

from nicegui import ui

from bcat.drawing.geometry import BridgeGeometry, stl
from bcat.stages.state import StageState

# Warna tetap, karena WebGL tidak membaca variabel CSS; nilainya sama dengan di theme.py.
LIGHT = {"surface": "#f5f7fb", "deck": "#d5d9e0", "pier": "#aeb6c3", "new": "#6aabf1", "wet": "#f47230",
         "edge": "#374151", "cantilever": "#257de0", "bottom": "#f47230", "top": "#1baf7a"}
DARK = {"surface": "#121620", "deck": "#7d889c", "pier": "#56627a", "new": "#338ced", "wet": "#e76624",
        "edge": "#cbd3e0", "cantilever": "#7db0fb", "bottom": "#ff9a62", "top": "#4cd6a0"}
VIEWS = {"samping": ("Samping", (0.0, -1.0, 0.18)), "miring": ("Miring", (-0.55, -0.8, 0.45)),
         "atas": ("Atas", (0.0, -0.001, 1.0)), "bawah": ("Bawah", (-0.45, -0.8, -0.35))}
FOV = 35.0


class BridgeScene:
    def __init__(self, g: BridgeGeometry, dark: bool):
        self.colors = DARK if dark else LIGHT
        points = [p for b in g.blocks for p in b.outer.reshape(-1, 3)]
        points += [p for x in g.prisms for p in x.shell()[0]]
        low, high = ([f(p[k] for p in points) for k in range(3)] for f in (min, max))
        self.origin = [(a + b) / 2 for a, b in zip(low, high)]
        self.size = math.dist(low[:2], high[:2])
        a, b = g.frames([g.layout.deck_start, g.layout.deck_end])
        self.heading = math.atan2(b.y - a.y, b.x - a.x)
        self.scene = ui.scene(1200, 460, grid=False, background_color=self.colors["surface"], click_events=[],
                              camera=ui.scene.perspective_camera(fov=FOV, near=1, far=self.size * 10)).classes(
                                  "isi-gambar w-full rounded-lg overflow-hidden")
        # Roda tetikus menggulir halaman sampai gambarnya diklik.
        self.scene.zoom_enabled = False
        self.scene.on("pointerdown", lambda: self._zoom(True)).on("mouseleave", lambda: self._zoom(False))
        self.parts: dict[str, tuple] = {}
        self.shown: dict[object, object] = {}
        with self.scene:
            for block in g.blocks:
                self.parts[block.block.name] = self._solid(block.shell())
            self.piers = [(p, self._solid(p.shell())) for p in g.prisms]
            self.lines = [(t, self.scene.polyline([[float(v - o) for v, o in zip(p, self.origin)] for p in points])
                           .material(self.colors[t.kind])) for t, _, points in g.tendons]
        self.look("miring", 0.0)

    def _solid(self, shell) -> tuple:
        """Permukaan dan garis tepinya."""
        url = "data:model/stl;base64," + base64.b64encode(stl(shell, self.origin)).decode()
        return self.scene.stl(url), self.scene.stl(url, wireframe=True).material(self.colors["edge"], 0.55)

    def look(self, name: str, duration: float = 0.4) -> None:
        """Arah pandang terhadap garis dari ujung ke ujung dek."""
        along, across, up = VIEWS[name][1]
        c, s, far = math.cos(self.heading), math.sin(self.heading), self.size * 0.74
        self.scene.move_camera(*(far * v for v in (along * c - across * s, along * s + across * c, up)),
                               0.0, 0.0, 0.0, duration=duration)

    def _zoom(self, on: bool) -> None:
        self.scene.zoom_enabled = on

    def _set(self, item, value, apply) -> None:
        """Kirim hanya yang berubah; satu stage biasanya mengubah beberapa ruas saja."""
        if self.shown.get(item) != value:
            self.shown[item] = value
            apply(value)

    def _paint(self, pair: tuple, visible: bool, faces: bool, color: str, opacity: float = 1.0) -> None:
        solid, edges = pair
        self._set((solid.id, "visible"), visible and faces, solid.visible)
        self._set((edges.id, "visible"), visible, edges.visible)
        self._set((solid.id, "material"), (color, opacity), lambda v: solid.material(*v))

    def show(self, state: StageState | None, tendons: bool, lines: bool) -> None:
        """``state`` kosong: jembatan jadi. ``lines``: hanya garis tepi, supaya tendon di dalam terlihat."""
        colors = self.colors
        for name, pair in self.parts.items():
            wet = state is not None and name in state.wet
            new = state is not None and name in state.new_blocks
            self._paint(pair, state is None or wet or name in state.blocks, not lines,
                        colors["wet" if wet else "new" if new else "deck"], 0.55 if wet else 1.0)
        for prism, pair in self.piers:
            self._paint(pair, state is None or prism.pier in state.piers, not lines, colors["pier"])
        for t, line in self.lines:
            self._set((line.id, "visible"), tendons and (state is None or t.group in state.tendons), line.visible)
