# Sections views without gaps — design

## Intent

Every Lovelace `sections` view leaves empty space under a short section that
sits next to a tall one. The owner wants the blocks packed with no gap between
them, at every screen width, while keeping the sections (headings, grouping,
categories) as they are.

## Why config alone cannot do it

`hui-sections-view` (frontend 20261125.5) lays sections out in a CSS grid with
auto-height **rows**: each row is as tall as its tallest section.
`dense_section_placement` (already on in most views) only back-fills
horizontal span holes. Section heights also change at runtime (visibility
conditions, todo lists), so re-ordering or `row_span` fixes one width at one
moment at best.

## Approaches

1. **Keep `type: sections`, change only the packing** — chosen. A CSS
   multi-column flow replaces the row grid: sections stack in columns with
   no vertical gap; wide sections span the full width.
2. Dashboard Layout Card V2 (`sections-layout-v2`, HACS) — about 3 months
   old, one more dependency for the same result.
3. Convert to masonry views (layout-card) — loses the sections editor and
   every `grid_options` width. Last resort.

Trade-off accepted by the owner: reading order becomes column by column.
Revised after measuring: a section spanning 2 of 3 columns, widened to the
full width, left a hole worse than the grid (Plantes at 1900 px), so a view
showing such a section at the current width keeps HA's grid instead.

## Design

- **Injection by a Lovelace module, not a theme.** Users run different themes
  (`default`, `Graphite Auto`), and the Graphite files are generated upstream;
  a theme rule would reach some devices only and vanish on regeneration.
  The module `nivuus-sections-masonry.js` adds one stylesheet to every
  `hui-sections-view` shadow root (existing and future instances), whatever
  the theme or device.
- **The rule**, in view mode only:
  - `.content` becomes `display: block` with
    `column-count: var(--content-column-count)` and the view's own
    `--column-gap`, so the column count still follows HA's width breakpoints;
  - `.section` gets `break-inside: avoid` and `--row-gap` as bottom
    padding (a margin is truncated at a column break);
  - a section whose `--column-span` is not 1 gets `column-span: all`;
  - a visible section spanning more than 1 but fewer than all columns keeps
    the whole view on HA's grid.
- **Edit mode keeps the native grid**: drag and drop of sections relies on
  it. The module toggles the rule off when `lovelace.editMode` is true.
- **Where it lives**: versioned in this package under
  `stack/config/www/nivuus-sections-masonry/`, added to `OWNED_TREES`.
  Loaded by `frontend: extra_module_url` from a package fragment the install
  hook rewrites (`config/packages/nivuus_sections_masonry.yaml`, `?v=` = the
  module's content hash), so a fresh install gets it and an update busts the
  31-day `/local` cache. Revised from a one-off `lovelace_resources`
  registration at the owner's request. No dashboard config changes.
- **Out of scope**: Santé (already masonry), Serveur and Map (strategies),
  gaps *inside* a section (incomplete tile rows — a separate `grid_options`
  pass if wanted).

## Done means

Measured, not eyeballed: on Maison, Salon and Bureau at 400, 800, 1200 and
1900 px wide, in each column the distance between a section's bottom and the
next one's top equals the view's row gap. Edit mode still drags sections.
