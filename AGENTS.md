# TerrainFlow

TerrainFlow is a local web library of original 3D terrain models for tabletop games and 3D printing. Read README.md before changing anything. The mockup mockups/library.html sets the agreed interface and filter behaviour. The editor is specified in docs/editor.md with the mockup mockups/editor.html. Use the terms from GLOSSARY.md.

## Stack

Python 3.12, Django, Django templates with HTMX, Three.js, SQLite, trimesh with numpy and scipy, PyMeshLab for self-intersections, manifold3d for boolean operations in the editor. Dependencies are managed with uv. Use Django Storage for files, Waitress for local serving and WhiteNoise for static assets. Do not add technologies outside this stack, a Node build step or a task queue without the user's approval.

Test with `uv run python manage.py test`. Use synthetic meshes built in code. Do not install packages or run benchmarks the user did not ask for.

## Rules

- Keep geometry analysis in the `geometry` package, which does not import Django. It takes STL bytes and returns a report.
- Store an uploaded STL byte for byte. Never rewrite, repair, recentre or rescale a stored file. Centre the model only in the viewer and the preview.
- Put library rules in service functions that run in a transaction. Keep views thin. Cover each acceptance scenario with a test.
- Do not write comments or docstrings that restate the code. Comment only what cannot be learned from the code itself, and keep it to the necessary minimum.
- Keep `data/` with the database, STL files and previews out of Git.
- Do not add vendor meshes to the repository, tests or model prompts. Original templates live outside version control.
- Take mating dimensions from local measurements only. Never infer socket offsets from nominal pitch or thumbnails.
- CAD checks do not confirm physical fit. Record a print result only when the operator reports one, and state the difference between CAD checks and verified print fit.
- archive/terrainflow-v1 is reference material. Its own rules are in archive/terrainflow-v1/AGENTS.md. style.md describes the design style for future generation and is not needed for library work.

## Agent skills

### Issue tracker

Issues and specs live as markdown files under `.scratch/<feature-slug>/` in this repo. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
