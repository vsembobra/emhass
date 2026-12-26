import { t } from './messages'
import { displayNumber } from './runtime'

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

// A number with fixed decimals; "—" for a value the report does not carry
// (a block stored by an older version may lack a field): one missing figure
// must not take the whole page down.
function fx(v, digits) { return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "—"; }

function share(v) { return v == null ? "—" : Math.round(v * 100) + "%"; }

// "-1.5 kWh (-63%)", or that the inverter limited the panels that day.
function missText(miss, unit) {
  if (!miss) return "";
  if (miss.partial) return t("miss_partial");
  if (miss.limitedHours) return t("miss_limited");
  const signed = (x, digits) => (x > 0 ? "+" : "") + displayNumber(x, digits);
  return signed(miss.kwh, 1) + unit + (miss.pct == null ? "" : " (" + signed(miss.pct, 0) + "%)");
}

export { esc, fx, share, missText };
