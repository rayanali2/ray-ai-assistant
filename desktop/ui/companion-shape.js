/**
 * The companion's outline, as one line that starts and ends on the screen edge.
 *
 * Measured from the edge outwards, so one function serves both sides. `out` is how far the
 * rail stands out; `reach` is how much further the detail goes, between `from` and `to`.
 */
function silhouette({ width, edge }, { top, bottom, out, reach, from, to }, { round = 18, flare = 14 } = {}) {
  const corners = [[0, top], [out, top]];
  if (reach > 0.5) corners.push([out, from], [out + reach, from], [out + reach, to], [out, to]);
  corners.push([out, bottom], [0, bottom]);

  // Drop points that repeat, or sit on a straight line between their neighbours.
  const near = (a, b) => Math.abs(a - b) < 0.5;
  const points = [];
  for (const point of corners) {
    const last = points.at(-1);
    if (last && near(last[0], point[0]) && near(last[1], point[1])) continue;
    const before = points.at(-2);
    if (before && ((near(before[0], last[0]) && near(last[0], point[0])) || (near(before[1], last[1]) && near(last[1], point[1])))) points.pop();
    points.push(point);
  }

  const x = (value) => Math.round((edge === "left" ? value : width - value) * 100) / 100;
  const y = (value) => Math.round(value * 100) / 100;
  const at = ([a, b]) => `${x(a)} ${y(b)}`;
  const length = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  const toward = (a, b, distance) => {
    const all = length(a, b) || 1;
    return [a[0] + ((b[0] - a[0]) * distance) / all, a[1] + ((b[1] - a[1]) * distance) / all];
  };

  const first = points[0];
  const final = points.at(-1);
  const lip = Math.min(flare, out / 2);
  let path = `M${x(0)} ${y(first[1] - lip)}Q${at(first)} ${at([lip, first[1]])}`;
  for (let index = 1; index < points.length - 1; index += 1) {
    const [previous, corner, next] = points.slice(index - 1, index + 2);
    const radius = Math.min(round, length(previous, corner) / 2, length(corner, next) / 2);
    path += `L${at(toward(corner, previous, radius))}Q${at(corner)} ${at(toward(corner, next, radius))}`;
  }
  return `${path}L${at([lip, final[1]])}Q${at(final)} ${x(0)} ${y(final[1] + lip)}Z`;
}

if (typeof module !== "undefined") module.exports = { silhouette };
