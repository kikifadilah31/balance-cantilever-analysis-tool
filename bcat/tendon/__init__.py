"""Tendon generator — MIDAS prestress tendon profile (.mct) from the box model.

Integrated with the box-girder pipeline: the node table (STA, bottom-slab
elevation, cross-slope) is derived from the generated section coordinates
(`node_table.derive_nodes`), so tendons follow the parametric box shape.
"""
