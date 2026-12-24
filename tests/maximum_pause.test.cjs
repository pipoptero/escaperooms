const test = require('node:test');
const assert = require('node:assert/strict');
const planner = require('../route-planner.js');
const rooms = require('../catalog.json').catalogo;
const get = id => rooms.find(r => r.id === id);

test('Barcelona pause only excludes new proposals for the ten identified games', () => {
  const ids = ["nave-ulysses", "gangsters", "hospital-abandonado", "hotel-overlook", "la-mazmorra-la-ultima-partida", "oscuridad", "prisioneros-de-alkaban", "refugio-27", "sherlock-holmes", "maldita-fama"];
  const cfg = {zone:{level:'city',value:'Barcelona'},players:4,count:3,priority:'recommended'};
  for (const id of ids) {
    const room = get(id);
    assert.equal(room.empresa,'Maximum Escape');
    assert.equal(room.ciudad,'Barcelona');
    assert.equal(room.pausa_reservas,true);
    assert.equal(planner.recommendationFit(room,0),null);
    assert.equal(planner.recommendationFit(room,4),null);
    assert.equal(planner.candidate(room,cfg),null);
  }
  assert.equal(planner.build(ids.map(get),cfg).available,0);
  for (const id of ['cordyceps','la-avalancha','laboratorio-secreto','sherlock-holmes-831511']) {
    const room = get(id);
    assert.ok(!room.pausa_reservas);
    assert.ok(planner.recommendationFit(room,4));
    assert.ok(planner.candidate(room,{...cfg,zone:{level:'city',value:room.ciudad}}) || !room.ciudad);
  }
});
