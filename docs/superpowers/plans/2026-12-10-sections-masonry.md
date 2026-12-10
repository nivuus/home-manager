# Sections masonry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pack the sections of every Lovelace `sections` view into columns with no vertical gap, at every width, without touching any dashboard config.

**Architecture:** A Lovelace module patches `hui-sections-view.prototype.updated` to adopt one shared stylesheet into each view's shadow root and to mark the host `nivuus-masonry` outside edit mode. The stylesheet turns `.content` into a CSS multi-column flow; wide sections span all columns. The module ships in this package's stack as an owned tree.

**Tech Stack:** plain ES module (no build), Lit-based HA frontend 20261125.5, Python 3 install hook and its standalone tests.

**Spec:** `docs/superpowers/specs/2026-12-10-sections-masonry-design.md`

## Global Constraints

- No dashboard (`.storage/lovelace.*`) is modified.
- Edit mode keeps HA's native grid (section drag and drop).
- Column count follows HA's own `--content-column-count`; gaps use the view's `--column-gap` / `--row-gap`.
- Code, comments and commits in English; no file over 500 lines; tests are standalone scripts run by `make test`.

## Review Focus

- A view switched to edit mode and back: masonry turns off, then on again, without reload.
- A section hidden by a visibility condition: no empty slot left in its column.
- A section with `column_span: 2` in a 3-column view: spans the full width (accepted trade-off), never overlaps.
- Narrow phone width (1 column): sections keep their order and the row gap.
- A browser that loads the dashboard before the module: the next `hass` update applies it.

---

### Task 1: The module, shipped as an owned tree

**Files:**
- Create: `stack/config/www/nivuus-sections-masonry/nivuus-sections-masonry.js`
- Modify: `hooks/install.py` (`OWNED_TREES`, and the module docstring rule 3 if it lists owned trees)
- Test: `tests/test_install_hook.py`

**Interfaces:**
- Produces: served URL `/local/nivuus-sections-masonry/nivuus-sections-masonry.js`; host attribute `nivuus-masonry`; section attribute `nivuus-wide`.

- [ ] **Step 1: Write the failing test** in `tests/test_install_hook.py`, modelled on the `nivuus_vpn` block: install over a dest whose `config/www/nivuus-sections-masonry/` holds a stale `old.js`; check `"an update over nivuus-sections-masonry succeeds"` (returncode 0), `"a file removed from nivuus-sections-masonry does not survive"` (`old.js` absent), `"nivuus-sections-masonry is laid down"` (the `.js` exists); and that a sibling `config/www/community/` file survives (`"www neighbours of nivuus-sections-masonry survive"`).
- [ ] **Step 2: Run** `python3 tests/test_install_hook.py` — expected: the new checks FAIL.
- [ ] **Step 3: Write the module.** `whenDefined('hui-sections-view')`, wrap `prototype.updated` (call the original first), then `apply(view)`: adopt the shared `CSSStyleSheet` once, `toggleAttribute('nivuus-masonry', !view.lovelace?.editMode)`, and on each `.section` toggle `nivuus-wide` when `style.getPropertyValue('--column-span').trim()` is not `''`/`'1'`. CSS, scoped to `:host([nivuus-masonry])`: `.content {display:block; column-count: var(--content-column-count); column-gap: var(--column-gap)}`, `.section {break-inside: avoid; margin-bottom: var(--row-gap)}`, `.section[nivuus-wide] {column-span: all}`. Add `"config/www/nivuus-sections-masonry"` to `OWNED_TREES`.
- [ ] **Step 4: Run** `make test` — expected: all suites pass.
- [ ] **Step 5: Commit** `feat(lovelace): pack sections views into columns with no gaps`.

### Task 2: Deploy, register, measure

**Files:** none in the repo (live host only).

- [ ] **Step 1:** Copy the module to `/opt/nivuus/home-manager/config/www/nivuus-sections-masonry/` (what the install hook will do on the next update).
- [ ] **Step 2:** Register it with the `lovelace/resources/create` WebSocket call: `{res_type: "module", url: "/local/nivuus-sections-masonry/nivuus-sections-masonry.js?v=1"}`. Back up `.storage/lovelace_resources` first (`.backup-masonry-20261210`).
- [ ] **Step 3:** With Playwright and the owner's long-lived token, open Maison, Salon, Bureau at 400, 800, 1200, 1900 px. For each column, measure `next.top - prev.bottom` between consecutive non-wide sections. Expected: equals the computed `--row-gap` (±1 px) everywhere. Screenshot each.
- [ ] **Step 4:** Toggle edit mode: `nivuus-masonry` absent, `.content` computed `display` is `grid`; leave edit mode: attribute back.

### Task 3: Record the decision

**Files:**
- Modify: `CLAUDE.md` (one entry under "Décisions à ne pas défaire", English)

- [ ] **Step 1:** Add: sections views are packed by `nivuus-sections-masonry` (why: row grid leaves gaps; theme route rejected because users run different, generated themes); registered by hand in `lovelace_resources`, bump `?v=` on change.
- [ ] **Step 2: Commit** `docs: record the sections masonry module`, open the PR.
