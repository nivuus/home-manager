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
//   - a section spanning more than one column spans them all;
//   - edit mode keeps the native grid, which section drag and drop needs.
//
// It is loaded as a Lovelace resource rather than through a theme: users run
// different themes, some generated upstream, and a theme rule would reach
// some devices only. Bump the ?v= of the resource URL when this file changes.

const MASONRY_ATTR = "nivuus-masonry";
const WIDE_ATTR = "nivuus-wide";

const sheet = new CSSStyleSheet();
sheet.replaceSync(`
  :host([${MASONRY_ATTR}]) .content {
    display: block;
    column-count: var(--content-column-count);
    column-gap: var(--column-gap);
  }
  :host([${MASONRY_ATTR}]) .section {
    break-inside: avoid;
    margin-bottom: var(--row-gap);
  }
  :host([${MASONRY_ATTR}]) .section[${WIDE_ATTR}] {
    column-span: all;
  }
`);

function isWide(section) {
  const span = section.style.getPropertyValue("--column-span").trim();
  return span !== "" && span !== "1";
}

function apply(view) {
  const root = view.shadowRoot;
  if (!root) return;
  if (!root.adoptedStyleSheets.includes(sheet)) {
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
  }
  view.toggleAttribute(MASONRY_ATTR, !view.lovelace?.editMode);
  for (const section of root.querySelectorAll(".content > .section")) {
    section.toggleAttribute(WIDE_ATTR, isWide(section));
  }
}

customElements.whenDefined("hui-sections-view").then((viewClass) => {
  const proto = viewClass.prototype;
  const updated = proto.updated;
  proto.updated = function (changedProperties) {
    updated.call(this, changedProperties);
    apply(this);
  };
});
