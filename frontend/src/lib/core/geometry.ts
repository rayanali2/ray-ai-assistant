/**
 * The brain, as pure geometry.
 *
 * A sphere is displaced into two folded hemispheres by one scalar field. The folds
 * (sulci) are where that field runs low, so the luminous paths drawn over the
 * surface are the surface's own contours rather than a texture laid on top. Each
 * path carries its arc length, which is what lets a signal travel along it.
 */

export type Vec3 = [number, number, number];

export interface BrainMesh {
  positions: Float32Array;
  normals: Float32Array;
  /** 0 in the bottom of a fold, 1 on the crown of a ridge. */
  ridge: Float32Array;
  indices: Uint32Array;
}

/** One instance per segment: ax ay az bx by bz lengthA lengthB seed weight. */
export const SEGMENT_STRIDE = 10;

export interface BrainPaths {
  segments: Float32Array;
  count: number;
}

const fract = (x: number) => x - Math.floor(x);
const hash = (x: number, y: number, z: number) =>
  fract(Math.sin(x * 127.1 + y * 311.7 + z * 74.7) * 43758.5453);
const fade = (t: number) => t * t * (3 - 2 * t);
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const smoothstep = (a: number, b: number, x: number) =>
  fade(Math.max(0, Math.min(1, (x - a) / (b - a))));

/** Value noise in [-1, 1]. */
export function noise3(x: number, y: number, z: number): number {
  const ix = Math.floor(x), iy = Math.floor(y), iz = Math.floor(z);
  const u = fade(x - ix), v = fade(y - iy), w = fade(z - iz);
  const at = (i: number, j: number, k: number) => hash(ix + i, iy + j, iz + k);
  const low = lerp(lerp(at(0, 0, 0), at(1, 0, 0), u), lerp(at(0, 1, 0), at(1, 1, 0), u), v);
  const high = lerp(lerp(at(0, 0, 1), at(1, 0, 1), u), lerp(at(0, 1, 1), at(1, 1, 1), u), v);
  return lerp(low, high, w) * 2 - 1;
}

/**
 * Grow the folds.
 *
 * Cortex folds into ridges of nearly constant width, which noise cannot imitate: it
 * leaves bald patches next to tangles. Short-range reinforcement against longer-range
 * inhibition (the mechanism behind fingerprints and zebra stripes) does produce that
 * spacing, so it is run on the sphere itself. The midline is pinned low so the two
 * hemispheres meet in a fissure.
 */
export function growFolds(vertices: Vec3[], faces: number[], steps = 26): Float32Array {
  const n = vertices.length;
  const start = new Uint32Array(n + 1);
  for (let i = 0; i < faces.length; i += 1) start[faces[i] + 1] += 1;
  for (let i = 0; i < n; i += 1) start[i + 1] += start[i];
  const fill = start.slice(0, n);
  const near = new Uint32Array(faces.length);
  // On a closed mesh each vertex is followed by each neighbour exactly once.
  for (let i = 0; i < faces.length; i += 3)
    for (let k = 0; k < 3; k += 1) near[fill[faces[i + k]]++] = faces[i + ((k + 1) % 3)];

  let a = new Float32Array(n), b = new Float32Array(n);
  const blur = (from: Float32Array, passes: number): Float32Array => {
    a.set(from);
    for (let p = 0; p < passes; p += 1) {
      for (let i = 0; i < n; i += 1) {
        let sum = 0;
        for (let k = start[i]; k < start[i + 1]; k += 1) sum += a[near[k]];
        b[i] = a[i] * 0.4 + (sum / (start[i + 1] - start[i])) * 0.6;
      }
      [a, b] = [b, a];
    }
    return a.slice();
  };
  let field = new Float32Array(n);
  vertices.forEach(([x, y, z], i) => {
    // Alike but not mirrored, as hemispheres are.
    const side = x < 0 ? 0.35 : 0;
    field[i] = noise3(Math.abs(x) * 5 + side, y * 5 - side, z * 5 + side);
  });
  for (let step = 0; step < steps; step += 1) {
    const close = blur(field, 2);
    const wide = blur(close, 6);
    const next = new Float32Array(n);
    for (let i = 0; i < n; i += 1) {
      const pin = Math.exp(-((vertices[i][0] / 0.05) ** 2));
      next[i] = Math.tanh((close[i] - wide[i]) * 7) * (1 - pin) - pin;
    }
    field = next;
  }
  return blur(field, 2);
}

/** `fold` runs from -1 at the bottom of a sulcus to 1 on the crown of a gyrus. */
export function displace(d: Vec3, fold: number): { point: Vec3; ridge: number } {
  const [x, y, z] = d;
  const ax = Math.abs(x);
  const crown = smoothstep(-0.75, 0.55, fold);
  const fissure = Math.exp(-((ax / 0.1) ** 2)) * smoothstep(-0.45, 0.2, y);
  // The lateral fissure runs up and back along the side of each hemisphere.
  const lateral =
    Math.exp(-(((y + 0.1 - z * 0.28) / 0.075) ** 2)) * smoothstep(0.45, 0.8, ax) * smoothstep(-0.6, 0, z);
  const cerebellum = Math.exp(
    -(((ax - 0.34) / 0.34) ** 2 + ((y + 0.62) / 0.26) ** 2 + ((z + 0.66) / 0.32) ** 2),
  );
  const r = (1 - 0.2 * fissure) * (0.9 + 0.1 * crown) * (1 - 0.05 * lateral) * (1 + 0.1 * cerebellum);
  const width = 0.83 - 0.1 * Math.max(0, z);
  const height = y < 0 ? 0.62 : 0.78;
  return {
    point: [x * width * r, (y * height + 0.04) * r, z * r],
    ridge: crown * (1 - 0.7 * fissure),
  };
}

/** `parents[i]` are the two coarser vertices that vertex i was placed between. */
function icosphere(subdivisions: number) {
  const parents: [number, number][] = [];
  const t = (1 + Math.sqrt(5)) / 2;
  const raw: Vec3[] = [
    [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t],
    [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
  ];
  const unit = ([x, y, z]: Vec3): Vec3 => {
    const l = Math.hypot(x, y, z);
    return [x / l, y / l, z / l];
  };
  const vertices = raw.map(unit);
  let faces = [
    0, 11, 5, 0, 5, 1, 0, 1, 7, 0, 7, 10, 0, 10, 11, 1, 5, 9, 5, 11, 4, 11, 10, 2, 10, 7, 6, 7, 1, 8,
    3, 9, 4, 3, 4, 2, 3, 2, 6, 3, 6, 8, 3, 8, 9, 4, 9, 5, 2, 4, 11, 6, 2, 10, 8, 6, 7, 9, 8, 1,
  ];
  for (let level = 0; level < subdivisions; level += 1) {
    const cache = new Map<number, number>();
    const middle = (a: number, b: number) => {
      const key = Math.min(a, b) * 1e6 + Math.max(a, b);
      const hit = cache.get(key);
      if (hit !== undefined) return hit;
      const [p, q] = [vertices[a], vertices[b]];
      parents[vertices.length] = [a, b];
      vertices.push(unit([p[0] + q[0], p[1] + q[1], p[2] + q[2]]));
      cache.set(key, vertices.length - 1);
      return vertices.length - 1;
    };
    const next: number[] = [];
    for (let i = 0; i < faces.length; i += 3) {
      const [a, b, c] = [faces[i], faces[i + 1], faces[i + 2]];
      const [ab, bc, ca] = [middle(a, b), middle(b, c), middle(c, a)];
      next.push(a, ab, ca, b, bc, ab, c, ca, bc, ab, bc, ca);
    }
    faces = next;
  }
  return { vertices, faces, parents };
}

/**
 * Walk the contour `fold = level` across the mesh and chain it into paths.
 *
 * Every crossed triangle contributes one segment between two mesh edges, and the
 * neighbouring triangle shares that edge, so following edges stitches segments into
 * continuous lines with a running arc length.
 */
function contour(
  directions: Vec3[], faces: number[], field: Float32Array, level: number, weight: number, out: number[],
) {
  const links = new Map<number, number[]>();
  const points = new Map<number, Vec3>();
  const size = directions.length;
  const crossing = (a: number, b: number): number | null => {
    const fa = field[a] - level, fb = field[b] - level;
    if (fa < 0 === fb < 0) return null;
    const key = Math.min(a, b) * size + Math.max(a, b);
    if (!points.has(key)) {
      const t = fa / (fa - fb);
      const [p, q] = [directions[a], directions[b]];
      const d: Vec3 = [lerp(p[0], q[0], t), lerp(p[1], q[1], t), lerp(p[2], q[2], t)];
      const l = Math.hypot(...d);
      const { point } = displace([d[0] / l, d[1] / l, d[2] / l], level);
      points.set(key, [point[0] * 1.006, point[1] * 1.006, point[2] * 1.006]);
    }
    return key;
  };
  for (let i = 0; i < faces.length; i += 3) {
    const [a, b, c] = [faces[i], faces[i + 1], faces[i + 2]];
    const hits = [crossing(a, b), crossing(b, c), crossing(c, a)].filter((k): k is number => k !== null);
    if (hits.length !== 2) continue;
    for (const [from, to] of [hits, [hits[1], hits[0]]]) {
      const list = links.get(from);
      if (list) list.push(to);
      else links.set(from, [to]);
    }
  }
  const seen = new Set<number>();
  for (const start of links.keys()) {
    if (seen.has(start)) continue;
    const chain: number[] = [start];
    seen.add(start);
    for (let current: number | undefined = start; current !== undefined; ) {
      const next: number | undefined = links.get(current)?.find((k) => !seen.has(k));
      if (next !== undefined) {
        seen.add(next);
        chain.push(next);
      }
      current = next;
    }
    if (chain.length < 9) continue; // Specks read as noise, not as pathways.
    const seed = fract(Math.sin(start * 12.9898) * 43758.5453);
    let length = 0;
    for (let i = 1; i < chain.length; i += 1) {
      const p = points.get(chain[i - 1])!, q = points.get(chain[i])!;
      const step = Math.hypot(q[0] - p[0], q[1] - p[1], q[2] - p[2]);
      if (step > 0.12) continue;
      out.push(...p, ...q, length, length + step, seed, weight);
      length += step;
    }
  }
}

export function buildBrain(subdivisions = 6): { mesh: BrainMesh; paths: BrainPaths } {
  const { vertices, faces, parents } = icosphere(subdivisions);
  // Folds are several coarse edges wide, so they are grown one level down and
  // interpolated: a quarter of the work for the same shape.
  const coarse = icosphere(subdivisions - 1);
  const grown = growFolds(coarse.vertices, coarse.faces);
  const count = vertices.length;
  const positions = new Float32Array(count * 3);
  const normals = new Float32Array(count * 3);
  const ridge = new Float32Array(count);
  const field = new Float32Array(count);
  vertices.forEach((d, i) => {
    field[i] = i < grown.length ? grown[i] : (field[parents[i][0]] + field[parents[i][1]]) / 2;
    const result = displace(d, field[i]);
    positions.set(result.point, i * 3);
    ridge[i] = result.ridge;
  });
  for (let i = 0; i < faces.length; i += 3) {
    const [a, b, c] = [faces[i] * 3, faces[i + 1] * 3, faces[i + 2] * 3];
    const ux = positions[b] - positions[a], uy = positions[b + 1] - positions[a + 1], uz = positions[b + 2] - positions[a + 2];
    const vx = positions[c] - positions[a], vy = positions[c + 1] - positions[a + 1], vz = positions[c + 2] - positions[a + 2];
    const n: Vec3 = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
    for (const k of [a, b, c]) for (let j = 0; j < 3; j += 1) normals[k + j] += n[j];
  }
  for (let i = 0; i < count; i += 1) {
    const l = Math.hypot(normals[i * 3], normals[i * 3 + 1], normals[i * 3 + 2]) || 1;
    for (let j = 0; j < 3; j += 1) normals[i * 3 + j] /= l;
  }
  const out: number[] = [];
  contour(vertices, faces, field, -0.2, 1, out);
  contour(vertices, faces, field, 0.5, 0.22, out);
  return {
    mesh: { positions, normals, ridge, indices: new Uint32Array(faces) },
    paths: { segments: new Float32Array(out), count: out.length / SEGMENT_STRIDE },
  };
}

/** The dotted shell around the brain: latitude bands, so it reads as a field, not as dust. */
export function buildShell(bands = 58, perBand = 150): Float32Array {
  const out: number[] = [];
  for (let i = 0; i < bands; i += 1) {
    const phi = ((i + 0.5) / bands) * Math.PI;
    const n = Math.max(6, Math.round(perBand * Math.sin(phi)));
    for (let j = 0; j < n; j += 1) {
      const theta = (j / n) * Math.PI * 2 + (i % 2) * (Math.PI / n);
      const seed = hash(i, j, 3);
      if (seed < 0.22) continue;
      out.push(Math.sin(phi) * Math.cos(theta), Math.cos(phi), Math.sin(phi) * Math.sin(theta), seed);
    }
  }
  return new Float32Array(out);
}

/** The quiet swell beneath it. x and z in [-1, 1], plus a seed. */
export function buildFloor(columns = 210, rows = 44): Float32Array {
  const out: number[] = [];
  for (let r = 0; r < rows; r += 1)
    for (let c = 0; c < columns; c += 1)
      out.push((c / (columns - 1)) * 2 - 1, r / (rows - 1), hash(c, r, 9));
  return new Float32Array(out);
}
