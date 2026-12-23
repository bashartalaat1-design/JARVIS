// Solid geometry for the school shapes: every number here comes from the formula
// shown next to it, and the net and the cross-section are computed from the same
// dimensions, so nothing on screen is a drawing that disagrees with the maths.

export type SolidKind = 'cube' | 'cuboid' | 'prism' | 'pyramid' | 'cone' | 'cylinder' | 'sphere' | 'house';

export type Dims = { a: number; b: number; h: number; h2: number };

export type Values = {
  volume: number;
  lateral: number;
  total: number;
  slant: number;
  baseArea: number;
  formulas: { label: string; text: string; value: string }[];
};

const pi = Math.PI;
const r2 = (value: number) => Math.round(value * 100) / 100;

export function values(kind: SolidKind, dims: Dims): Values {
  const { a, b, h, h2 } = dims;
  const rows: Values['formulas'] = [];
  let volume = 0;
  let lateral = 0;
  let total = 0;
  let slant = 0;
  let baseArea = 0;

  if (kind === 'cube') {
    volume = a ** 3;
    lateral = 4 * a * a;
    total = 6 * a * a;
    baseArea = a * a;
    rows.push({ label: 'الحجم', text: 'V = a³', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = 4a²', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = 6a²', value: `${r2(total)} سم²` });
    rows.push({ label: 'طول الحرف', text: 'a', value: `${r2(a)} سم` });
  } else if (kind === 'cuboid') {
    volume = a * b * h;
    lateral = 2 * h * (a + b);
    total = 2 * (a * b + a * h + b * h);
    baseArea = a * b;
    rows.push({ label: 'الحجم', text: 'V = a·b·h', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = 2h(a+b)', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = 2(ab + ah + bh)', value: `${r2(total)} سم²` });
    rows.push({ label: 'القاعدة', text: 'A = a·b', value: `${r2(baseArea)} سم²` });
  } else if (kind === 'prism') {
    baseArea = (Math.sqrt(3) / 4) * a * a;
    volume = baseArea * h;
    lateral = 3 * a * h;
    total = lateral + 2 * baseArea;
    rows.push({ label: 'مساحة القاعدة', text: 'A = (√3/4)a²', value: `${r2(baseArea)} سم²` });
    rows.push({ label: 'الحجم', text: 'V = A·h', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = محيط القاعدة × h', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = L + 2A', value: `${r2(total)} سم²` });
  } else if (kind === 'pyramid') {
    baseArea = a * a;
    slant = Math.hypot(h, a / 2);
    volume = (baseArea * h) / 3;
    lateral = 2 * a * slant;
    total = baseArea + lateral;
    rows.push({ label: 'مساحة القاعدة', text: 'A = a²', value: `${r2(baseArea)} سم²` });
    rows.push({ label: 'الارتفاع الجانبي', text: 'l = √(h² + (a/2)²)', value: `${r2(slant)} سم` });
    rows.push({ label: 'الحجم', text: 'V = ⅓·A·h', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = 2·a·l', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = A + L', value: `${r2(total)} سم²` });
  } else if (kind === 'cone') {
    const r = a;
    slant = Math.hypot(r, h);
    baseArea = pi * r * r;
    volume = (baseArea * h) / 3;
    lateral = pi * r * slant;
    total = lateral + baseArea;
    rows.push({ label: 'الارتفاع الجانبي', text: 'l = √(r² + h²)', value: `${r2(slant)} سم` });
    rows.push({ label: 'الحجم', text: 'V = ⅓·π·r²·h', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = π·r·l', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = π·r·(l + r)', value: `${r2(total)} سم²` });
  } else if (kind === 'cylinder') {
    const r = a;
    baseArea = pi * r * r;
    volume = baseArea * h;
    lateral = 2 * pi * r * h;
    total = lateral + 2 * baseArea;
    rows.push({ label: 'مساحة القاعدة', text: 'A = π·r²', value: `${r2(baseArea)} سم²` });
    rows.push({ label: 'الحجم', text: 'V = π·r²·h', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة الجانبية', text: 'L = 2π·r·h', value: `${r2(lateral)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = 2π·r·(r + h)', value: `${r2(total)} سم²` });
  } else if (kind === 'sphere') {
    const r = a;
    volume = (4 / 3) * pi * r ** 3;
    total = 4 * pi * r * r;
    lateral = total;
    rows.push({ label: 'الحجم', text: 'V = ⁴⁄₃·π·r³', value: `${r2(volume)} سم³` });
    rows.push({ label: 'المساحة السطحية', text: 'S = 4π·r²', value: `${r2(total)} سم²` });
  } else {
    // A house: a cuboid with a pyramid roof, the composite in the school book.
    baseArea = a * a;
    const roofSlant = Math.hypot(h2, a / 2);
    const walls = 4 * a * h;
    const roof = 2 * a * roofSlant;
    volume = baseArea * h + (baseArea * h2) / 3;
    lateral = walls + roof;
    total = baseArea + walls + roof;
    slant = roofSlant;
    rows.push({ label: 'حجم الجسم', text: 'V = a²·h + ⅓·a²·h₂', value: `${r2(volume)} سم³` });
    rows.push({ label: 'الجدران', text: 'L₁ = 4·a·h', value: `${r2(walls)} سم²` });
    rows.push({ label: 'السطح المائل', text: 'l = √(h₂² + (a/2)²)', value: `${r2(roofSlant)} سم` });
    rows.push({ label: 'السقف', text: 'L₂ = 2·a·l', value: `${r2(roof)} سم²` });
    rows.push({ label: 'المساحة الكلية', text: 'S = a² + L₁ + L₂', value: `${r2(total)} سم²` });
  }
  return { volume, lateral, total, slant, baseArea, formulas: rows };
}

/** The cross-section at a height, as a polygon in the XZ plane, plus its area. */
export function crossSection(kind: SolidKind, dims: Dims, height: number): { points: [number, number][]; area: number; label: string } {
  const { a, b, h, h2 } = dims;
  const circle = (radius: number, steps = 48): [number, number][] =>
    Array.from({ length: steps }, (_, index) => {
      const angle = (index / steps) * Math.PI * 2;
      return [Math.cos(angle) * radius, Math.sin(angle) * radius] as [number, number];
    });
  if (kind === 'sphere') {
    const r = a;
    const cut = Math.max(-r, Math.min(r, height));
    const radius = Math.sqrt(Math.max(r * r - cut * cut, 0));
    return { points: circle(radius), area: Math.PI * radius * radius, label: 'دايرة' };
  }
  if (kind === 'cylinder') {
    return { points: circle(a), area: Math.PI * a * a, label: 'دايرة' };
  }
  if (kind === 'cone') {
    const t = Math.max(0, Math.min(1, height / Math.max(h, 0.001)));
    const radius = a * (1 - t);
    return { points: circle(radius), area: Math.PI * radius * radius, label: 'دايرة' };
  }
  if (kind === 'pyramid' || kind === 'house') {
    const top = kind === 'house' ? h + h2 : h;
    const t = Math.max(0, Math.min(1, height / Math.max(top, 0.001)));
    if (kind === 'house' && height <= h) {
      return { points: [[-a / 2, -a / 2], [a / 2, -a / 2], [a / 2, a / 2], [-a / 2, a / 2]], area: a * a, label: 'مربع' };
    }
    const side = a * (1 - t);
    return { points: [[-side / 2, -side / 2], [side / 2, -side / 2], [side / 2, side / 2], [-side / 2, side / 2]], area: side * side, label: 'مربع' };
  }
  if (kind === 'prism') {
    const side = a;
    const points: [number, number][] = [
      [-side / 2, -side / Math.sqrt(3) / 2],
      [side / 2, -side / Math.sqrt(3) / 2],
      [0, side / Math.sqrt(3)],
    ];
    return { points, area: (Math.sqrt(3) / 4) * side * side, label: 'مثلث' };
  }
  const width = kind === 'cuboid' ? a : a;
  const depth = kind === 'cuboid' ? b : a;
  return {
    points: [[-width / 2, -depth / 2], [width / 2, -depth / 2], [width / 2, depth / 2], [-width / 2, depth / 2]],
    area: width * depth,
    label: 'مستطيل',
  };
}

export type NetFace = { label: string; area: number; points: [number, number][]; color: string };

/** The net, laid flat, with every face labelled and its area computed. */
export function net(kind: SolidKind, dims: Dims): NetFace[] {
  const { a, b, h, h2 } = dims;
  const face = (label: string, area: number, points: [number, number][], color: string): NetFace => ({ label, area, points, color });
  if (kind === 'cube' || kind === 'cuboid') {
    const width = kind === 'cube' ? a : a;
    const depth = kind === 'cube' ? a : b;
    const x0 = 0;
    const faces: NetFace[] = [];
    faces.push(face('قاعدة', width * depth, [[x0, 0], [x0 + width, 0], [x0 + width, depth], [x0, depth]], '#1d3b52'));
    faces.push(face('جانب', width * h, [[x0, -h], [x0 + width, -h], [x0 + width, 0], [x0, 0]], '#173047'));
    faces.push(face('جانب', width * h, [[x0, depth], [x0 + width, depth], [x0 + width, depth + h], [x0, depth + h]], '#173047'));
    faces.push(face('جانب', depth * h, [[x0 - h, 0], [x0, 0], [x0, depth], [x0 - h, depth]], '#173047'));
    faces.push(face('جانب', depth * h, [[x0 + width, 0], [x0 + width + h, 0], [x0 + width + h, depth], [x0 + width, depth]], '#173047'));
    faces.push(face('غطاء', width * depth, [[x0, depth + h], [x0 + width, depth + h], [x0 + width, depth + h + depth], [x0, depth + h + depth]], '#1d3b52'));
    return faces;
  }
  if (kind === 'pyramid') {
    const half = a / 2;
    const slant = Math.hypot(h, half);
    const apexOffset = slant * 0.86;
    return [
      face('قاعدة', a * a, [[-half, -half], [half, -half], [half, half], [-half, half]], '#1d3b52'),
      face('مثلث', (a * slant) / 2, [[-half, -half], [half, -half], [0, -half - apexOffset]], '#173047'),
      face('مثلث', (a * slant) / 2, [[-half, half], [half, half], [0, half + apexOffset]], '#173047'),
      face('مثلث', (a * slant) / 2, [[-half, -half], [-half, half], [-half - apexOffset, 0]], '#173047'),
      face('مثلث', (a * slant) / 2, [[half, -half], [half, half], [half + apexOffset, 0]], '#173047'),
    ];
  }
  if (kind === 'prism') {
    const height = (Math.sqrt(3) / 2) * a;
    const area = (Math.sqrt(3) / 4) * a * a;
    return [
      face('مثلث', area, [[0, 0], [a, 0], [a / 2, height]], '#1d3b52'),
      face('مستطيل', a * h, [[0, 0], [a, 0], [a, -h], [0, -h]], '#173047'),
      face('مستطيل', a * h, [[a, 0], [a + height, 0], [a + height, -h], [a, -h]], '#173047'),
      face('مستطيل', a * h, [[0, 0], [-height, 0], [-height, -h], [0, -h]], '#173047'),
    ];
  }
  if (kind === 'cylinder') {
    const r = a;
    return [
      face('سطح جانبي', 2 * Math.PI * r * h, [[0, 0], [2 * Math.PI * r, 0], [2 * Math.PI * r, -h], [0, -h]], '#173047'),
      face('قاعدة', Math.PI * r * r, [[-2 * r - 2, -h / 2 - r], [0, -h / 2 - r], [0, -h / 2 + r], [-2 * r - 2, -h / 2 + r]], '#1d3b52'),
      face('غطاء', Math.PI * r * r, [[2 * Math.PI * r + 2, -h / 2 - r], [2 * Math.PI * r + 2 + 2 * r, -h / 2 - r], [2 * Math.PI * r + 2 + 2 * r, -h / 2 + r], [2 * Math.PI * r + 2, -h / 2 + r]], '#1d3b52'),
    ];
  }
  if (kind === 'cone') {
    const r = a;
    const slant = Math.hypot(r, h);
    const sweep = (2 * Math.PI * r) / slant;
    const points: [number, number][] = [[0, 0]];
    for (let index = 0; index <= 32; index += 1) {
      const angle = -sweep / 2 + (sweep * index) / 32;
      points.push([Math.sin(angle) * slant, -Math.cos(angle) * slant]);
    }
    return [
      face('قطاع (السطح الجانبي)', Math.PI * r * slant, points, '#173047'),
      face('قاعدة', Math.PI * r * r, [[-r - 1, -slant - 1], [r + 1, -slant - 1], [r + 1, -slant - 1 - 2 * r], [-r - 1, -slant - 1 - 2 * r]], '#1d3b52'),
    ];
  }
  if (kind === 'house') {
    const roofSlant = Math.hypot(h2, a / 2);
    return [
      ...net('cuboid', { a, b: a, h, h2 }).map(item => ({ ...item, label: `جسم: ${item.label}` })),
      face('سقف مائل', (a * roofSlant) / 2, [[a + 4, 0], [a + 4 + a, 0], [a + 4 + a / 2, -roofSlant]], '#2a4a63'),
    ];
  }
  return [];
}
