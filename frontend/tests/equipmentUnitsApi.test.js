import test from 'node:test';
import assert from 'node:assert/strict';
import {
  listEquipmentUnits, getEquipmentUnit, listInspections, hasEquipmentPermission,
  statusChoices, mayRequestRelease, buildInspection, createEquipmentUnit, changeUnitStatus,
  createInspection, retryInspection, canRetryInspection, releaseEquipmentUnit, unitWriteBlocked, creationBlocked,
  equipmentUnitErrorMessage, formatTaipeiSeconds,
} from '../src/api/equipmentUnitsApi.js';

const unit = (id = 1, status = 'maintenance') => ({
  unit_id: id, equipment_id: 2, asset_tag: `CAM-${id}`, unit_status: status,
  maintenance_cycle: 2, maintenance_started_at: null,
});
const inspection = (id = 1, fields = {}) => ({
  inspection_id: 5, unit_id: id, rental_id: null, inspector_id: 3,
  inspected_at: '2030-01-02T01:00:00Z', inspection_result: 'passed', damage_level: 0,
  notes: null, usage_days_since_service: null, maintenance_cycle: 2, ...fields,
});
const owner = { username: 'owner', mode: 'local', role: 'Owner', is_active: true, permissions: [] };
const admin = permissions => ({ role: 'Admin', is_active: true, permissions });
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
const reject = (code, status) => json({ error_code: code, message: 'server' }, status);

test('list units uses real optional filters and no client identity', async t => {
  const rows = [unit()];
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/equipment-units?equipment_id=2&unit_status=maintenance');
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.body, undefined);
    assert.equal(options.headers.Authorization, undefined);
    return json(rows);
  });
  assert.deepEqual(await listEquipmentUnits({ equipmentId: '2', status: 'maintenance' }), rows);
  assert.equal(spy.mock.callCount(), 1);
});

test('empty unfiltered list is allowed; no fake paging parameters', async t => {
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/equipment-units'); return json([]);
  });
  assert.deepEqual(await listEquipmentUnits(), []);
});

test('invalid ID, filter and pagination rejected before fetch', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json([]));
  for (const id of ['0', '01', '1/2', '1.0', '1e2', 2 ** 53, true, null]) {
    await assert.rejects(getEquipmentUnit(id), { code: 'invalid_unit_id' });
    await assert.rejects(listInspections(id), { code: 'invalid_unit_id' });
    await assert.rejects(listEquipmentUnits({ equipmentId: id }), { code: 'invalid_equipment_id' });
  }
  await assert.rejects(listEquipmentUnits({ status: 'rented' }), { code: 'invalid_unit_status' });
  for (const opts of [{ offset: -1 }, { limit: 0 }, { limit: 101 }, { offset: 2 ** 53 }]) {
    await assert.rejects(listInspections(1, opts), { code: 'invalid_pagination' });
  }
  assert.equal(spy.mock.callCount(), 0);
});

test('list refuses malformed, duplicate or mismatched results', async t => {
  for (const data of [{ items: [] }, [unit(), unit()], [{ ...unit(), unit_status: 'rented' }],
    [unit(1, 'available')], [{ ...unit(), equipment_id: 3 }], [{ ...unit(), asset_tag: '' }]]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(data));
    await assert.rejects(listEquipmentUnits({ equipmentId: 2, status: 'maintenance' }), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('unit detail validates exact ID and actual status enum', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/equipment-units/1'); return json(unit());
  });
  assert.deepEqual(await getEquipmentUnit('1'), unit());
  spy.mock.restore();
  t.mock.method(globalThis, 'fetch', async () => json(unit(2)));
  await assert.rejects(getEquipmentUnit(1), { code: 'invalid_response' });
});

test('inspection history preserves newest first and legacy null cycles', async t => {
  const data = [inspection(), inspection(1, { inspection_id: 4, maintenance_cycle: null })];
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/equipment-units/1/inspections?limit=20&offset=20'); return json(data);
  });
  assert.deepEqual(await listInspections(1, { offset: 20 }), data);
});

test('inspection history fails on wrong unit, malformed fields or old-first order', async t => {
  for (const rows of [[inspection(2)], [inspection(), inspection()],
    [inspection(1, { damage_level: 4 })], [inspection(1, { inspector_id: 0 })],
    [inspection(1, { inspected_at: '2030-01-01T00:00:00' })],
    [inspection(1, { maintenance_cycle: 0 })], [inspection(1, { notes: {} })],
    [inspection(1, { inspection_id: 4 }), inspection()],
    [inspection(1, { inspected_at: '2030-01-01T00:00:00Z' }), inspection(1, { inspection_id: 6 })]]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(rows));
    await assert.rejects(listInspections(1), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('inspection form uses strict integers, optional nulls and only client-owned fields', () => {
  assert.deepEqual(buildInspection({ inspection_result: 'failed', damage_level: '3', rental_id: '4',
    notes: ' 注意 ', usage_days_since_service: '0', inspector_id: 999, maintenance_cycle: 999 }), {
    inspection_result: 'failed', damage_level: 3, rental_id: 4, notes: '注意', usage_days_since_service: 0,
  });
  assert.deepEqual(buildInspection({ inspection_result: 'passed', damage_level: '1', rental_id: '', notes: ' ', usage_days_since_service: '' }), {
    inspection_result: 'passed', damage_level: 1, rental_id: null, notes: null, usage_days_since_service: null,
  });
  for (const bad of [{ inspection_result: '' }, { damage_level: 2 }, { damage_level: true },
    { damage_level: '1.0' }, { damage_level: '' }, { damage_level: -1 }, { damage_level: 4 },
    { rental_id: '0' }, { rental_id: 2 ** 53 }, { notes: 'x'.repeat(2001) }, { notes: 5 },
    { usage_days_since_service: -1 }, { usage_days_since_service: 2 ** 53 }]) {
    assert.throws(() => buildInspection({ inspection_result: 'passed', damage_level: 0, ...bad }), { code: 'invalid_inspection' });
  }
});

test('permissions remain separate and deny unknown or inactive accounts', async t => {
  assert.equal(hasEquipmentPermission(owner, 'view_products_inventory'), true);
  assert.equal(hasEquipmentPermission(admin(['view_products_inventory']), 'view_products_inventory'), true);
  assert.equal(hasEquipmentPermission(admin(['view_products_inventory']), 'manage_equipment'), false);
  assert.equal(hasEquipmentPermission(owner, 'manage_equipment'), true);
  assert.equal(hasEquipmentPermission(owner, 'update_equipment'), true);
  assert.equal(hasEquipmentPermission(owner, 'anything'), false);
  assert.equal(hasEquipmentPermission(admin(['manage_equipment']), 'update_equipment'), false);
  assert.equal(hasEquipmentPermission(admin(['update_equipment']), 'manage_equipment'), false);
  const spy = t.mock.method(globalThis, 'fetch', async () => json(unit()));
  for (const identity of [null, admin(['view_products_inventory']), { ...owner, is_active: false },
    { role: 'Customer', is_active: true, permissions: ['manage_equipment', 'update_equipment'] }]) {
    await assert.rejects(createEquipmentUnit({ equipment_id: 2, asset_tag: 'NEW' }, identity), { code: 'permission_denied' });
    await assert.rejects(changeUnitStatus(unit(), 'retired', identity), { code: 'permission_denied' });
    await assert.rejects(createInspection(unit(), { inspection_result: 'passed', damage_level: 0 }, identity), { code: 'permission_denied' });
    await assert.rejects(releaseEquipmentUnit(unit(), inspection(), identity), { code: 'permission_denied' });
  }
  assert.equal(spy.mock.callCount(), 0);
});

test('creation sends only equipment ID and asset tag', async t => {
  const data = { ...unit(10, 'available'), asset_tag: 'NEW' };
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/equipment-units');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), { equipment_id: 2, asset_tag: 'NEW' });
    return json(data, 201);
  });
  assert.deepEqual(await createEquipmentUnit({ equipment_id: '2', asset_tag: ' NEW ', unit_status: 'retired', unit_id: 9 }, admin(['manage_equipment'])), data);
  assert.equal(creationBlocked('NEW'), false);
});

test('invalid creation values rejected before fetch', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(unit()));
  for (const asset_tag of ['', '  ', 4, 'x'.repeat(101)]) {
    await assert.rejects(createEquipmentUnit({ equipment_id: 2, asset_tag }, owner), { code: 'invalid_asset_tag' });
  }
  assert.equal(spy.mock.callCount(), 0);
});

test('status choices never bypass release or reactivate retired unit', async t => {
  assert.deepEqual(statusChoices('available'), ['maintenance', 'retired']);
  assert.deepEqual(statusChoices('maintenance'), ['retired']);
  assert.deepEqual(statusChoices('retired'), []);
  const spy = t.mock.method(globalThis, 'fetch', async () => json(unit()));
  await assert.rejects(changeUnitStatus(unit(), 'available', owner), { code: 'invalid_status_transition' });
  await assert.rejects(changeUnitStatus(unit(1, 'retired'), 'maintenance', owner), { code: 'invalid_status_transition' });
  await assert.rejects(changeUnitStatus(unit(), 'rented', owner), { code: 'invalid_status_transition' });
  assert.equal(spy.mock.callCount(), 0);
});

for (const [id, before, after] of [[11, 'available', 'maintenance'], [12, 'maintenance', 'retired']]) {
  test(`status transition ${before} to ${after} sends only unit_status`, async t => {
    t.mock.method(globalThis, 'fetch', async (url, options) => {
      assert.equal(url, `/api/v1/equipment-units/${id}/status`);
      assert.equal(options.method, 'PATCH');
      assert.deepEqual(JSON.parse(options.body), { unit_status: after });
      return json(unit(id, after));
    });
    assert.deepEqual(await changeUnitStatus(unit(id, before), after, owner), unit(id, after));
  });
}

test('maintenance inspection uses backend-assigned inspector, time and cycle', async t => {
  const data = inspection(13, { notes: '確認', rental_id: 8 });
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/equipment-units/13/inspections');
    assert.equal(options.method, 'POST');
    assert.match(options.headers['Idempotency-Key'], /^[0-9a-f-]{36}$/);
    assert.equal(options.headers['X-Inspection-Cycle'], '2');
    assert.equal(decodeURIComponent(options.headers['X-Inspection-Actor']), JSON.stringify(['local', 'owner']));
    assert.deepEqual(JSON.parse(options.body), { inspection_result: 'passed', damage_level: 0,
      notes: '確認', rental_id: 8, usage_days_since_service: null });
    return json(data, 201);
  });
  assert.deepEqual(await createInspection(unit(13), { inspection_result: 'passed', damage_level: 0,
    notes: '確認', rental_id: 8, inspector_id: 123, maintenance_cycle: 123 }, owner), data);
});

test('inspection is denied for non-maintenance units before fetch', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(inspection()));
  for (const status of ['available', 'retired']) {
    await assert.rejects(createInspection(unit(1, status), { inspection_result: 'passed', damage_level: 0 }, owner),
      { code: 'invalid_status_transition' });
  }
  assert.equal(spy.mock.callCount(), 0);
});

test('release candidate requires latest pass, valid cycle, same unit, and maintenance', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(unit()));
  for (const row of [null, inspection(2), inspection(1, { inspection_result: 'failed' }),
    inspection(1, { damage_level: 2 }), inspection(1, { maintenance_cycle: null })]) {
    assert.equal(mayRequestRelease(unit(), row), false);
    await assert.rejects(releaseEquipmentUnit(unit(), row, owner), { code: 'inspection_required' });
  }
  assert.equal(mayRequestRelease(unit(1, 'retired'), inspection()), false);
  assert.equal(mayRequestRelease(unit(), inspection()), true);
  assert.equal(spy.mock.callCount(), 0);
});

test('release sends bodyless POST and relies on server to establish current cycle', async t => {
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/equipment-units/14/release'); assert.equal(options.method, 'POST');
    assert.equal(options.body, undefined);
    return json(unit(14, 'available'));
  });
  assert.deepEqual(await releaseEquipmentUnit(unit(14), inspection(14), owner), unit(14, 'available'));
});

for (const [status, code] of [
  [401, 'authentication_required'], [403, 'permission_denied'], [403, 'account_inactive'],
  [404, 'equipment_unit_not_found'], [409, 'equipment_unit_checked_out'], [409, 'inspection_cycle_mismatch'],
  [409, 'inspection_not_passed'], [409, 'stale_inspection'], [409, 'equipment_damage_not_acceptable'],
  [409, 'equipment_unit_retired'], [409, 'equipment_unit_not_in_maintenance'], [409, 'invalid_maintenance_cycle'],
  [409, 'inspection_required'], [503, 'authentication_unavailable'],
]) {
  test(`release definite rejection ${status} ${code}`, async t => {
    const spy = t.mock.method(globalThis, 'fetch', async () => reject(code, status));
    await assert.rejects(releaseEquipmentUnit(unit(20), inspection(20), owner), { code, status, uncertain: false });
    assert.equal(unitWriteBlocked(20), false);
    assert.ok(equipmentUnitErrorMessage({ code }));
    assert.equal(spy.mock.callCount(), 1);
  });
}

test('duplicate asset and active rental are clear rejections', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => reject('duplicate_asset_tag', 409));
  await assert.rejects(createEquipmentUnit({ equipment_id: 2, asset_tag: 'DUP' }, owner), { code: 'duplicate_asset_tag', uncertain: false });
  assert.equal(creationBlocked('DUP'), false);
  spy.mock.restore();
  t.mock.method(globalThis, 'fetch', async () => reject('equipment_unit_has_active_rentals', 409));
  await assert.rejects(changeUnitStatus(unit(), 'retired', owner), { code: 'equipment_unit_has_active_rentals', uncertain: false });
});

test('unknown write outcome blocks all further writes on that unit, not reads', async t => {
  for (const [i, respond] of [
    async () => { throw Error('network'); },
    async () => reject('equipment_release_conflict', 409),
    async () => json(unit(999, 'available')),
    async () => new Response('bad gateway', { status: 502 }),
  ].entries()) {
    const id = 30 + i;
    const spy = t.mock.method(globalThis, 'fetch', respond);
    await assert.rejects(releaseEquipmentUnit(unit(id), inspection(id), owner), { uncertain: true });
    assert.equal(unitWriteBlocked(id), true);
    await assert.rejects(changeUnitStatus(unit(id), 'retired', owner), { code: 'operation_blocked' });
    await assert.rejects(createInspection(unit(id), { inspection_result: 'passed', damage_level: 0 }, owner), { code: 'operation_blocked' });
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
    const read = t.mock.method(globalThis, 'fetch', async () => json(unit(id)));
    assert.equal((await getEquipmentUnit(id)).unit_id, id);
    read.mock.restore();
  }
});

test('uncertain creation locks trimmed asset tag against repeat', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => { throw Error('network'); });
  await assert.rejects(createEquipmentUnit({ equipment_id: 2, asset_tag: ' LOST ' }, owner), { uncertain: true });
  assert.equal(creationBlocked('LOST'), true);
  await assert.rejects(createEquipmentUnit({ equipment_id: 2, asset_tag: 'LOST' }, owner), { code: 'operation_blocked' });
  assert.equal(spy.mock.callCount(), 1);
});

test('concurrent unit mutations cannot cross each other', async t => {
  let resolve;
  const spy = t.mock.method(globalThis, 'fetch', () => new Promise(done => { resolve = done; }));
  const first = changeUnitStatus(unit(40), 'retired', owner);
  await assert.rejects(releaseEquipmentUnit(unit(40), inspection(40), owner), { code: 'operation_blocked' });
  assert.equal(spy.mock.callCount(), 1);
  resolve(json(unit(40, 'retired')));
  await first;
  assert.equal(unitWriteBlocked(40), false);
});

test('invalid inspection response cannot be declared success', async t => {
  t.mock.method(globalThis, 'fetch', async () => json(inspection(41, { maintenance_cycle: null }), 201));
  await assert.rejects(createInspection(unit(41), { inspection_result: 'passed', damage_level: 0 }, owner), { uncertain: true });
  assert.equal(unitWriteBlocked(41), true);
});

test('authentication failure is not represented as empty inventory or history', async t => {
  t.mock.method(globalThis, 'fetch', async () => reject('authentication_unavailable', 503));
  await assert.rejects(listEquipmentUnits(), { code: 'authentication_unavailable' });
  await assert.rejects(getEquipmentUnit(1), { code: 'authentication_unavailable' });
  await assert.rejects(listInspections(1), { code: 'authentication_unavailable' });
});


test('maintenance metadata is additive, validated and displayed as Taipei seconds', async t => {
  const row = { ...unit(), maintenance_cycle: 2, maintenance_started_at: '2026-01-01T16:59:59.999Z' };
  const spy = t.mock.method(globalThis, 'fetch', async () => json(row));
  assert.deepEqual(await getEquipmentUnit(1), row);
  assert.equal(formatTaipeiSeconds(row.maintenance_started_at), '2026-01-02 00:59:59');
  assert.equal(formatTaipeiSeconds(null), '—');
  spy.mock.restore();
  for (const bad of [{ maintenance_cycle: -1 }, { maintenance_cycle: undefined }, { maintenance_started_at: '2026-01-01T16:59:59' }]) {
    const other = t.mock.method(globalThis, 'fetch', async () => json({ ...row, ...bad }));
    await assert.rejects(getEquipmentUnit(1), { code: 'invalid_response' });
    other.mock.restore();
  }
});

test('ambiguous inspection retries exact key, payload and cycle, even after status changes', async t => {
  const requests = [];
  const fields = { inspection_result: 'passed', damage_level: 0, notes: 'original' };
  let call = 0;
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    requests.push([path, options.headers, options.body]);
    if (++call === 1) throw new Error('lost response');
    if (call === 2) return reject('permission_denied', 403);
    return json(inspection(71, { notes: 'original' }), 201);
  });
  await assert.rejects(createInspection(unit(71), fields, owner), { code: 'inspection_retry_required', uncertain: true });
  fields.notes = 'modified';
  assert.equal(canRetryInspection(71, { ...owner, username: 'other' }), false);
  await assert.rejects(retryInspection(71, { ...owner, username: 'other' }), { code: 'operation_blocked' });
  await assert.rejects(createInspection(unit(71), fields, owner), { code: 'operation_blocked' });
  await assert.rejects(releaseEquipmentUnit(unit(71), inspection(71), owner), { code: 'operation_blocked' });
  await assert.rejects(retryInspection(71, owner), { code: 'inspection_retry_required' });
  assert.equal(unitWriteBlocked(71), true);
  assert.deepEqual(await retryInspection(71, owner), inspection(71, { notes: 'original' }));
  assert.deepEqual(requests[0], requests[1]);
  assert.deepEqual(requests[1], requests[2]);
  assert.equal(unitWriteBlocked(71), false);
});

test('double submit is blocked and a distinct confirmed operation gets a new key', async t => {
  let resolve;
  const keys = [];
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    keys.push(options.headers['Idempotency-Key']);
    if (keys.length === 1) return new Promise(r => { resolve = r; });
    return json(inspection(72), 201);
  });
  const fields = { inspection_result: 'passed', damage_level: 0 };
  const first = createInspection(unit(72), fields, owner);
  await assert.rejects(createInspection(unit(72), fields, owner), { code: 'operation_blocked' });
  await assert.rejects(retryInspection(72, owner), { code: 'operation_blocked' });
  resolve(json(inspection(72), 201));
  await first;
  await createInspection(unit(72), fields, owner);
  assert.equal(keys.length, 2);
  assert.notEqual(keys[0], keys[1]);
});

test('first definite rejection allows correction with fresh key; key conflict remains blocked', async t => {
  const keys = [];
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    keys.push(options.headers['Idempotency-Key']);
    return keys.length === 1 ? reject('inspection_cycle_mismatch', 409) : reject('idempotency_conflict', 409);
  });
  const fields = { inspection_result: 'passed', damage_level: 0 };
  await assert.rejects(createInspection(unit(73), fields, owner), { code: 'inspection_cycle_mismatch', uncertain: false });
  assert.equal(unitWriteBlocked(73), false);
  await assert.rejects(createInspection(unit(73), fields, owner), { code: 'inspection_retry_required' });
  assert.notEqual(keys[0], keys[1]);
  assert.equal(unitWriteBlocked(73), true);
  assert.equal(canRetryInspection(73, owner), false);
});

test('missing cycle prevents request and a mismatched response cycle remains ambiguous', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json(inspection(74, { maintenance_cycle: 3 }), 201));
  const fields = { inspection_result: 'passed', damage_level: 0 };
  await assert.rejects(createInspection({ ...unit(74), maintenance_cycle: undefined }, fields, owner), { code: 'invalid_maintenance_cycle' });
  assert.equal(fetch.mock.callCount(), 0);
  await assert.rejects(createInspection(unit(74), fields, owner), { code: 'inspection_retry_required' });
  assert.equal(canRetryInspection(74, owner), true);
});

test('reload marker retains write protection without storing inspection content or key', async t => {
  const store = new Map([['rental.inspection.pending.75', '1']]);
  t.mock.method(globalThis, 'fetch', async () => { throw new Error('must not fetch'); });
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    getItem: key => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: key => store.delete(key),
  } });
  try {
    assert.equal(unitWriteBlocked(75), true);
    assert.equal(canRetryInspection(75, owner), false);
    await assert.rejects(createInspection(unit(75), { inspection_result: 'passed', damage_level: 0 }, owner), { code: 'operation_blocked' });
    await assert.rejects(retryInspection(75, owner), { code: 'operation_blocked' });
    assert.deepEqual([...store], [['rental.inspection.pending.75', '1']]);
  } finally {
    if (previous) Object.defineProperty(globalThis, 'sessionStorage', previous);
    else delete globalThis.sessionStorage;
  }
});
