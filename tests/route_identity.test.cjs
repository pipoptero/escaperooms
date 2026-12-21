const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = require('node:fs').readFileSync(require.resolve('../index.html'), 'utf8');

test('partial route keeps original stop numbers, groups pins and skips polyline', async () => {
  const labels = [];
  const node = {isConnected:true};
  const room = id => ({id,nombre:id});
  const context = {
    savedRouteRoomIds: r => r.roomIds, savedRouteCatalogRoom:room,
    routePlannerReliableLocation: r => r.id === 'missing' ? null : {lat:1, lon:r.id === 'far' ? 4 : 2},
    ensureLeafletAssets: async () => true, escapeHtml: String, document:{getElementById:()=>node},
    L:{map:()=>({fitBounds(){}}),tileLayer:()=>({addTo(){}}),
       marker:()=>({addTo:()=>({bindPopup:value=>labels.push(value)})}),
       latLngBounds:()=>({pad(){}}),polyline:()=>assert.fail('invented route')}
  };
  for (const name of ['function savedRouteMapHtml(', 'async function initSavedRouteMap(']) {
    const i = source.indexOf(name);
    assert.ok(i > 0);
    vm.runInNewContext(source.slice(i,source.indexOf('\n}', i)+2),context);
  }
  const route={roomIds:['A','missing','B','far']};
  assert.match(context.savedRouteMapHtml(route), /2. missing/);
  await context.initSavedRouteMap(route);
  assert.deepEqual(labels,['1. A<br>3. B','4. far']);
  assert.doesNotMatch(context.savedRouteMapHtml({roomIds:['missing']}),/id="saved-route-map"/);
});

// Isolated read model only. Never apply this to account data before migration review.
test('legacy names cannot assign personal history to a homonym', () => {
  const rooms = require('../catalog.json').catalogo.filter(r => r.nombre === 'Pesadillas');
  const resolve = entry => {
    if (entry.catalogId) return rooms.find(r=>r.id===entry.catalogId);
    const matches = rooms.filter(r=>r.nombre===entry.nombre && (!entry.empresa || r.empresa===entry.empresa));
    return matches.length===1 ? matches[0] : undefined;
  };
  for (const field of ['favorite','done']) {
    assert.equal(resolve({nombre:'Pesadillas',[field]:true}),undefined);
    assert.equal(resolve({nombre:'Pesadillas',empresa:'Golden Pop',[field]:true}).id,'pesadillas');
    assert.equal(resolve({catalogId:'pesadillas-827641',[field]:true}).ciudad,'Orihuela');
  }
});
