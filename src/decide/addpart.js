// 新增器件：放置一颗新器件并把它的引脚接到指定网络。
// 与 replace.js 的区别：不删任何东西，纯粹"多出来一颗"（接口换代时的 CC 下拉、保护管、滤波电容）。
const A = (__CLI__.args || {});
const out = { steps: [], connected: 0, miss: [], pins: [] };

const ctxInfo = await __EDA__.context();
const projectId = ctxInfo.projectId;
const ctx = ctxInfo.ctx;

// 1) 放置：围绕锚点试偏移，要求新引脚与已有器件引脚不碰撞
const occupied = [];
for (const d of (A.occupants || [])) {
  const ps = await __EDA__.pinsOf(ctx, d);
  for (const p of ps) occupied.push({ x: p.x, y: p.y });
}
const CLEAR = 8;
const clearOf = (x, y) => !occupied.some(o => Math.abs(o.x - x) < CLEAR && Math.abs(o.y - y) < CLEAR);

const OFFS = [[0,0],[140,0],[-140,0],[0,140],[0,-140],[140,140],[-140,140],[0,280],[280,0],[-280,0]];
let pins = null, usedOff = null;
for (const [dx, dy] of OFFS) {
  const r = await eda.sch_SourcePrimitiveComponent.add({
    ...ctx, libraryUuid: A.libraryUuid, name: A.name,
    x: A.anchorX + dx, y: A.anchorY + dy, designator: A.designator
  });
  if (!r || !r.ok) continue;
  const ps = await __EDA__.pinsOf(ctx, A.designator);
  if (ps.length && ps.every(p => clearOf(p.x, p.y))) { pins = ps; usedOff = [dx, dy]; break; }
  const pid = r.value && r.value.primitiveId;
  if (pid) await eda.sch_SourcePrimitiveComponent.remove({ ...ctx, primitiveId: pid });
}
if (!pins) throw new Error('找不到无碰撞的放置位置');
out.steps.push('placed ' + A.designator + ' @offset ' + usedOff.join(','));

// 2) 落盘后重读引脚几何（避免坐标未稳定）
await __EDA__.persist(projectId);
pins = await __EDA__.pinsOf(ctx, A.designator);
if (!pins.length) throw new Error('放置后读不到引脚');
out.pins = pins.map(p => p.pinNumber + ':' + p.pinName);

// 3) 按脚号连线
const byNumber = {};
for (const p of pins) byNumber[String(p.pinNumber)] = p;
for (const item of (A.pinNets || [])) {
  const p = byNumber[String(item.number)];
  if (!p) { out.miss.push(item.number + ':' + item.net + '(无此脚)'); continue; }
  const ok = await __EDA__.connectPin(ctx, p, item.net);
  if (ok) out.connected++; else out.miss.push(item.number + ':' + item.net + '(引线失败)');
  out.steps.push(`pin ${item.number}(${p.pinName}) -> ${item.net}`);
}
await __EDA__.persist(projectId);
return out;
