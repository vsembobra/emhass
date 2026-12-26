// Canvas cannot resolve CSS variables. Read the same palette as the DOM
// once per panel load, including any overrides applied before startup.
const root = getComputedStyle(document.documentElement);
const colors = new Map();

export function themeColor(name) {
  if (!colors.has(name)) colors.set(name, root.getPropertyValue('--' + name).trim());
  return colors.get(name);
}
