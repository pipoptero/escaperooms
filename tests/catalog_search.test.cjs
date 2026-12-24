const {test} = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(require.resolve('../index.html'), 'utf8');
const catalog = require('../catalog.json').catalogo;
const room = id => catalog.find(r => r.id === id);
const scope = {VaultRoutePlanner: require('../route-planner.js'), communityOf: r => r.comunidad};
for (const name of ['normalizedKey','oneCatalogEdit','catalogRelevance','recommendationFit']) {
  const start = source.indexOf('function ' + name + '(');
  assert.ok(start > 0);
  require('node:vm').runInNewContext((name === 'catalogRelevance' ? 'const searchFields = new WeakMap();' : '')
    + source.slice(start, source.indexOf('\n}', start) + 2), scope);
}
const score = (id, text) => {
  const q = scope.normalizedKey(text);
  return scope.catalogRelevance(room(id), q, q.split(' '));
};

test('catalog matches across fields and keeps distinct identities', () => {
  assert.ok(score('pesadillas', 'Pesadillas Barcelona'));
  assert.equal(score('pesadillas-827641', 'Pesadillas Barcelona'), 0);
  assert.ok(score('pesadillas-827641', 'Orihuela Pesadillas'));
  assert.ok(score('pesadillas', 'Pop Pesadillas Gólden'));
  assert.ok(score('cordyceps', 'Barcelona Cordyceps'));
  assert.equal(score('cordyceps', 'Cordiceps'), 1);
  assert.equal(score('cordyceps', 'Cordipxes'), 0);
  assert.equal(score('cordyceps', 'co'), 0);
  assert.equal(score('cordyceps', 'zzzzzzzzz'), 0);
  assert.ok(score('pesadillas', 'Pesadillas') > score('la-pesadilla', 'Pesadillas'));
});

test('exact capacity, compulsory teams and unavailable rooms', () => {
  const fit = (id,n) => scope.recommendationFit(room(id), n);
  assert.equal(fit('space-base-extermination',4),'single');
  for (const n of [5,9,16]) assert.equal(fit('space-base-extermination',n),'split');
  assert.equal(fit('space-base-extermination',17),null);
  assert.equal(fit('horror-asylum',8),'single');
  assert.equal(fit('horror-asylum',9),null);
  for (const n of [4,5,12]) assert.equal(fit('battlestar',n),'split');
  assert.equal(fit('battlestar',13),null);
  assert.equal(scope.recommendationFit({},5),'unknown');
  assert.equal(scope.recommendationFit({min_personas:6},5),null);
  assert.equal(scope.recommendationFit({abierto:false},0),null);
  assert.equal(fit('el-misterio-de-don-quijote',4),null);
});

test('shared availability and group limits, including routes', () => {
  const planner = scope.VaultRoutePlanner;
  const config = {zone:{level:'city',value:'Zaragoza'},players:2,count:3,priority:'recommended'};
  const closed = catalog.filter(r => r.abierto === false);
  assert.ok(closed.length >= 6);
  for (const r of closed) {
    assert.equal(planner.playerCompatibility(r, r.min_personas || 4).eligible,false);
    assert.equal(scope.recommendationFit(r,0),null);
  }
  const routes = planner.build(catalog,config).proposals;
  assert.ok(routes.length && routes.every(route => route.items.every(item => item.room.abierto !== false)));
  const box = room('augustus-explorador'), party = room('virus-party');
  for (const n of [2,7,8,60,61,80]) {
    assert.equal(scope.recommendationFit(box,n),'portable');
    assert.equal(planner.playerCompatibility(box,n).eligible,false);
  }
  for (const n of [1,81,99]) assert.equal(scope.recommendationFit(box,n),null);
  for (const n of [7,8,30,31,99,100,101]) {
    const fit = n < 8 || n > 100 ? null : n <= 30 ? 'split' : 'portable';
    assert.equal(scope.recommendationFit(party,n),fit);
    assert.equal(planner.playerCompatibility(party,n).eligible,fit === 'split');
    const cfg = {...config,zone:{level:'city',value:party.ciudad},players:n,count:1};
    assert.equal(planner.build([party],cfg).available,fit === 'split' ? 1 : 0);
  }
  for (const n of [4,5,8,9,16,17,99]) {
    for (const id of ['space-base-extermination','battlestar','horror-asylum','virus']) {
      const r = room(id);
      assert.equal(planner.playerCompatibility(r,n).eligible,!!scope.recommendationFit(r,n));
    }
  }
  assert.equal(scope.recommendationFit(room('virus'),10),'children');
  assert.equal(scope.recommendationFit(room('virus'),11),null);
});

test('Evermore keeps its ID and Hereda stays historical only', () => {
  const game = room('evermore');
  assert.equal(game.empresa, 'Neverland Escape');
  assert.equal(game.ciudad, 'Terrassa');
  assert.equal(game.provincia, 'Barcelona');
  assert.equal(game.duracion, 90);
  assert.ok(score('evermore', 'Evermore Terrassa'));
  const planner = scope.VaultRoutePlanner;
  const config = {zone:{level:'city',value:'Terrassa'},count:1,priority:'recommended'};
  for (const n of [1,2,7,8]) {
    const valid = n >= 2 && n <= 7;
    assert.equal(!!scope.recommendationFit(game,n),valid);
    assert.equal(planner.build([game],{...config,players:n}).available,valid ? 1 : 0);
  }
  const past = room('hereda-como-puedas');
  assert.equal(past.abierto,false);
  for (const n of [0,12,21]) {
    assert.equal(scope.recommendationFit(past,n),null);
    assert.equal(planner.build([past],{...config,zone:{level:'city',value:'Madrid'},players:n}).available,0);
  }
});
