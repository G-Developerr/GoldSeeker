export type Tile<T> = { item: T; x: number; y: number; w: number; h: number };

/** Boxes whose area follows `size`, packed so that they stay close to squares (Bruls, Huizing, van Wijk). The items
 * come largest first; the whole of `w` × `h` is filled. */
export function treemap<T>(items: T[], size: (t: T) => number, w: number, h: number): Tile<T>[] {
  const left = items.map((item) => ({ item, a: Math.max(0, size(item)) })).filter((x) => x.a > 0);
  const sum = left.reduce((s, x) => s + x.a, 0);
  const out: Tile<T>[] = [];
  if (!sum || w <= 0 || h <= 0) return out;
  const k = (w * h) / sum;
  let [x, y, rw, rh] = [0, 0, w, h];
  const worst = (row: number[], side: number) => {
    const s = row.reduce((a, b) => a + b, 0);
    return Math.max((side * side * Math.max(...row)) / (s * s), (s * s) / (side * side * Math.min(...row)));
  };
  for (let i = 0; i < left.length; ) {
    const side = Math.min(rw, rh);
    const row = [left[i].a * k];
    let j = i + 1;
    while (j < left.length && worst([...row, left[j].a * k], side) <= worst(row, side)) row.push(left[j++].a * k);
    const thick = row.reduce((a, b) => a + b, 0) / side;
    let along = 0;
    row.forEach((a, n) => {
      const len = a / thick;
      const item = left[i + n].item;
      out.push(rw >= rh ? { item, x, y: y + along, w: thick, h: len } : { item, x: x + along, y, w: len, h: thick });
      along += len;
    });
    if (rw >= rh) [x, rw] = [x + thick, rw - thick];
    else [y, rh] = [y + thick, rh - thick];
    i = j;
  }
  return out;
}
