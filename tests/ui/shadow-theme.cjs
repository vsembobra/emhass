const fs = require('node:fs');
const path = require('node:path');
const css = fs.readFileSync(path.join(__dirname, '../../addon_emhass_shadow/frontend/src/theme.css'), 'utf8');
const palette = new Map(Array.from(css.matchAll(/--([\w-]+):\s*([^;]+);/g), m => [m[1], m[2]]));
module.exports = function themeColor(name) {
  if (!palette.has(name)) throw new Error('Missing theme color: ' + name);
  return palette.get(name);
};
