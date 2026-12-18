# TerrainFlow 0.1 (archive)

These rules applied to the archived prototype. They were moved here from the repository root when the TerrainFlow library stack was chosen. They apply only to work on this archive.

Use this repository to extend a local, repeatable workflow for original miniature walls. Read README.md and style.md. Test with python -m unittest -v. When testing the AI boundary, use a stub unless a live call is requested.

Keep the CAD engine deterministic. A design is numeric JSON. Do not execute code from a recipe. Change a single design by creating a new name and passing --base. Preserve any previous recipes. A new motif needs schema.json, flow.prompt, geometry.decorate and tests. Keep connector geometry and the decorative surface separate. Geometry changes invalidate the mechanical test fingerprint.

Use local measurements for mating dimensions. Never infer socket offsets from nominal pitch or thumbnails. Do not add vendor meshes to the repository or to model prompts. Original templates live outside version control. Use synthetic shapes for automated tests. Only record a physical test if the operator actually reports one. Report the difference between CAD checks and verified print fit.
