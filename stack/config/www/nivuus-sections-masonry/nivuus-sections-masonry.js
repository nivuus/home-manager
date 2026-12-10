// Packs the sections of every Lovelace "sections" view into columns, with no
// vertical gap between them.
//
// Home Assistant lays sections out in a CSS grid of auto-height rows: every
// row is as tall as its tallest section, so a short section next to a tall
// one leaves empty space below it. dense_section_placement only back-fills
// horizontal holes. This module replaces the row grid with a CSS multi-column
// flow, in view mode only:
//   - the column count stays HA's own --content-column-count, so it still
//     follows HA's width breakpoints;
//   - a section spanning every column spans the full width;
//   - a section spanning some columns but not all cannot be expressed in a
//     multi-column flow (it would widen to the full width and leave a hole
//     beside the section next to it), so a view showing one at the current
//     width keeps HA's grid, which already places it side by side;
//   - edit mode keeps the native grid, which section drag and drop needs.
//
// It is loaded through `frontend: extra_module_url` (hooks/frontend_module.py)
// rather than a theme: users run different themes, some generated upstream,
// and a theme rule would reach some devices only.

const MASONRY_ATTR = "nivuus-masonry";
const WIDE_ATTR = "nivuus-wide";

const sheet = new CSSStyleSheet();
sheet.replaceSync(`
  :host([${MASONRY_ATTR}]) .content {
    display: block;
    column-count: var(--content-column-count);
    column-gap: var(--column-gap);
  }
  /* Padding, not margin: a margin is truncated at a column break, so the
     last section of a column would touch the full-width section below. */
  :host([${MASONRY_ATTR}]) .section {
    break-inside: avoid;
    box-sizing: border-box;
    padding-bottom: var(--row-gap);
  }
  :host([${MASONRY_ATTR}]) .section[${WIDE_ATTR}] {
    column-span: all;
  }
`);

// Both custom properties are private to Home Assistant's sections view. If a
// frontend update renames one, the view must keep its native grid and say
// so, never fall back to a guessed value: a guessed column count of 1 would
// silently turn every view into a single column.
let warned = false;

function readCount(element, property) {
  const value = Number(element.style.getPropertyValue(property));
  return Number.isInteger(value) && value >= 1 ? value : null;
}

function warnOnce() {
  if (warned) return;
  warned = true;
  console.warn(
    "nivuus-sections-masonry: --content-column-count or --column-span is " +
      "missing from hui-sections-view; keeping Home Assistant's grid."
  );
}

function isShown(section) {
  return getComputedStyle(section).display !== "none";
}

function apply(view) {
  const root = view.shadowRoot;
  const wrapper = root?.querySelector(".wrapper");
  if (!wrapper) return;
  if (!root.adoptedStyleSheets.includes(sheet)) {
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
  }
  const columns = readCount(wrapper, "--content-column-count");
  const sections = [...root.querySelectorAll(".content > .section")].map(
    (element) => ({ element, span: readCount(element, "--column-span") })
  );
  if (columns === null || sections.some(({ span }) => span === null)) {
    warnOnce();
    view.removeAttribute(MASONRY_ATTR);
    return;
  }
  const partial = sections.some(
    ({ element, span }) => span > 1 && span < columns && isShown(element)
  );
  view.toggleAttribute(MASONRY_ATTR, !view.lovelace?.editMode && !partial);
  for (const { element, span } of sections) {
    element.toggleAttribute(WIDE_ATTR, span > 1);
  }
}

// Loaded twice (an old Lovelace resource left beside the frontend fragment),
// the second copy must not wrap the first: the view is patched once.
const PATCHED = Symbol.for("nivuus-sections-masonry");

customElements.whenDefined("hui-sections-view").then((viewClass) => {
  const proto = viewClass.prototype;
  if (proto[PATCHED]) return;
  proto[PATCHED] = true;
  const updated = proto.updated;
  proto.updated = function (changedProperties) {
    updated.call(this, changedProperties);
    apply(this);
  };
});
