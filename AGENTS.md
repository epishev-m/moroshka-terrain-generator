# TerrainFlow

TerrainFlow is a local web library of original 3D terrain models for tabletop games and 3D printing. Read README.md, docs/library.md and docs/plan.md before changing anything. The mockup mockups/library.html sets the agreed interface and filter behaviour.

## Stack

Python 3.12, Django, Django templates with HTMX, Three.js, SQLite, trimesh with numpy and scipy, PyMeshLab for self-intersections. Dependencies are managed with uv. The section «Стек и архитектура» in docs/plan.md is the source of truth. Do not add technologies outside it, a Node build step or a task queue without the user's approval.

Test with `uv run python manage.py test`. Use synthetic meshes built in code. Do not install packages or run benchmarks the user did not ask for.

## Rules

- Keep geometry analysis in the `geometry` package, which does not import Django. It takes STL bytes and returns a report.
- Store an uploaded STL byte for byte. Never rewrite, repair, recentre or rescale a stored file. Centre the model only in the viewer and the preview.
- Put library rules in service functions that run in a transaction. Keep views thin. Cover each acceptance scenario in docs/library.md with a test.
- Keep `data/` with the database, STL files and previews out of Git.
- Do not add vendor meshes to the repository, tests or model prompts. Original templates live outside version control.
- Take mating dimensions from local measurements only. Never infer socket offsets from nominal pitch or thumbnails.
- CAD checks do not confirm physical fit. Record a print result only when the operator reports one, and state the difference between CAD checks and verified print fit.
- archive/terrainflow-v1 is reference material. Its own rules are in archive/terrainflow-v1/AGENTS.md. style.md describes the design style for future generation and is not needed for library work.
