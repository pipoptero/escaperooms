const {test} = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(require.resolve('../index.html'), 'utf8');
const catalog = require('../catalog.json').catalogo;
const room = id => catalog.find(r => r.id === id);
const scope = {communityOf: r => r.comunidad};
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
