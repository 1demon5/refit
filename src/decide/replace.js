// Case A 落地：同封装换芯（删旧器件 → 原位放新器件 → 按原网络逐脚重连）
// 入参 __CLI__.args = { designator, newName, newLibraryUuid, x, y, pinNets:[{number, net}] }
// 依赖 bridge.PRELUDE 的 __EDA__.context / pinsOf / connectPin / persist

const A = (__CLI__.args || {});
const out = { steps: [], connected: 0, miss: [], oldDevice: null, newDevice: A.newName, conflicts: [] };

const ctxInfo = await __EDA__.context();
const projectId = ctxInfo.projectId;
const found = await __EDA__.locate(ctxInfo, A.designator);
if (!found) throw new Error('找不到器件 ' + A.designator + '（已搜索图页：' + ctxInfo.pages.join(',') + '）');
const ctx = found.ctx;
out.page = found.pageName;

// 1) 取旧器件信息（型号 + 位号 + 引脚 + 真实坐标）
const c0 = found.comp;
// 未显式指定坐标时，用器件**当前位置**。写死坐标会把两个器件放到同一点，
// 引脚落到别人的导线上，网表被污染（实测：C7 被放到 C6 位置，C7.1 串进 XTAL_IN）。
const curX = (A.x === undefined || A.x === null) ? c0.x : A.x;
const curY = (A.y === undefined || A.y === null) ? c0.y : A.y;
out.oldDevice = (c0.props && (c0.props['Manufacturer Part'] || c0.props.Device)) || c0.primitiveId;

const oldPins = await __EDA__.pinsOf(ctx, A.designator);
out.steps.push('old pins: ' + oldPins.length);

// 2) 删旧
const rm = await eda.sch_SourcePrimitiveComponent.remove({ ...ctx, primitiveId: c0.primitiveId });
out.steps.push('remove: ' + (rm && rm.ok));

// 2b) 收集占用坐标（其他器件引脚）——新符号几何可能不同，原地重放会撞线
const occupied = [];
for (const d of (A.occupants || [])) {
  if (d === A.designator) continue;
  const ps = await __EDA__.pinsOf(ctx, d);
  for (const p of ps) occupied.push({ x: p.x, y: p.y });
}
const CLEAR = 8;
function clearOf(x, y) {
  return !occupied.some(o => Math.abs(o.x - x) < CLEAR && Math.abs(o.y - y) < CLEAR);
}

// 2c) 依次尝试偏移，找到引脚不撞其他器件的位置
const OFFS = [[0,0],[120,0],[-120,0],[0,120],[0,-120],[120,120],[-120,120],[0,240],[240,0]];
let placedPins = null, usedOff = null;
for (const [dx, dy] of OFFS) {
  const add = await eda.sch_SourcePrimitiveComponent.add({
    ...ctx, libraryUuid: A.newLibraryUuid, name: A.newName,
    x: curX + dx, y: curY + dy, designator: A.designator
  });
  if (!add || !add.ok) continue;
  const ps = await __EDA__.pinsOf(ctx, A.designator);
  if (ps.length && ps.every(p => clearOf(p.x, p.y))) { placedPins = ps; usedOff = [dx, dy]; break; }
  const pid = add.value && add.value.primitiveId;
  if (pid) await eda.sch_SourcePrimitiveComponent.remove({ ...ctx, primitiveId: pid });
}
if (!placedPins) throw new Error('找不到无碰撞的放置位置（新器件引脚与现有器件冲突）');
out.offset = usedOff;
out.steps.push('placed @offset ' + usedOff.join(','));

// 等落盘后【重新读一次引脚几何】再连线。
// 实测坑：刚 add 完立刻读 getGeometry，坐标可能还没稳定，线会画到错位置，
// 落盘后表现为"引脚悬空"——而 connectPin 依然返回 ok（第 9 个假成功）。
await __EDA__.persist(projectId);
let newPins = await __EDA__.pinsOf(ctx, A.designator);
const moved = newPins.filter(p => {
  const q = placedPins.find(x => String(x.pinNumber) === String(p.pinNumber));
  return !q || q.x !== p.x || q.y !== p.y;
});
if (!newPins.length) throw new Error('放置后读不到引脚几何');
out.steps.push('pin geometry re-read: ' + newPins.length + '，位置有变化 ' + moved.length);
out.pinsMoved = moved.length;

// 3) 按「原网络的引脚号」逐脚重连 —— 引脚号对不上就记冲突，不猜
const byNumber = {};
for (const p of newPins) byNumber[String(p.pinNumber)] = p;
for (const item of (A.pinNets || [])) {
  const p = byNumber[String(item.number)];
  if (!p) { out.miss.push(item.number + ':' + item.net + '(无此脚)'); continue; }
  const ok = await __EDA__.connectPin(ctx, p, item.net);
  if (ok) out.connected++;
  else { out.miss.push(item.number + ':' + item.net + '(引线失败)'); }
  if (item.name && p.pinName && String(item.name).toUpperCase() !== String(p.pinName).toUpperCase()) {
    out.conflicts.push(`脚${item.number} 原名${item.name} 新名${p.pinName}`);
  }
}

await __EDA__.persist(projectId);
return out;
