"use strict";
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {performance} = require("node:perf_hooks");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const bundle = {};
runInNewContext(readFileSync(join(__dirname, "../data/d3-geo.min.js"), "utf8"), bundle);
const {d3} = bundle;
const {groupPlaces, layoutMarkers, bindGlobeGestures, MAX_MARKERS, PAGE_SIZE} = require("../globe.js");
function projectAt(center, width, height) {
    const projection = d3.geoOrthographic().scale(Math.min(width,height)*.43)
        .translate([width/2,height/2]).rotate(center.map(n=>-n));
    return place => {
        const point = [place.lon, place.lat];
        return d3.geoDistance(center,point) < Math.PI/2-.025 ? projection(point) : null;
    };
}
function assertDisjoint(markers) {
    for (const [i, a] of markers.entries()) for (const b of markers.slice(i+1)) {
        assert.ok(a.bounds[2] <= b.bounds[0] || b.bounds[2] <= a.bounds[0] ||
                  a.bounds[3] <= b.bounds[1] || b.bounds[3] <= a.bounds[1]);
    }
}
test("one Vancouver marker for 300 dense photos, including grid boundaries", () => {
    const photos=Array.from({length:300}, (_,i)=>({
        id:"photo-"+i, lat:49.17+(i%19)*.009, lon:-123.19+(i%17)*.008
    }));
    const groups=groupPlaces(photos);
    for (const [w,h] of [[360,330],[720,540]]) {
        const project=projectAt([-123.12,49.25],w,h);
        const markers=layoutMarkers(groups,project,w,h);
        assert.equal(markers.length,1);
        assert.equal(markers[0].count,300);
        const members=markers[0].groups.flatMap(x=>x.members);
        assert.equal(new Set(members.map(x=>x.id)).size,300);
        assert.equal(members.slice(0,PAGE_SIZE).length,3);
        assert.equal(layoutMarkers(groupPlaces([...photos].reverse()),project,w,h)[0].place.id,markers[0].place.id);
    }
});
test("10,000 worldwide photos stay capped and collision-free while rotating", () => {
    const photos=Array.from({length:10000},(_,i)=>({id:"photo-"+i,lat:-80+(i%113)*1.41,lon:-179+(i%127)*2.79}));
    const groups=groupPlaces(photos);
    const samples=[];
    for (let i=0;i<120;i++) {
        const start=performance.now();
        const markers=layoutMarkers(groups,projectAt([i*3-180,40*Math.sin(i/12)],720,540),720,540);
        samples.push(performance.now()-start);
        assert.ok(markers.length<=MAX_MARKERS);
        assertDisjoint(markers);
    }
    samples.sort((a,b)=>a-b);
    console.log(`10,000 photos, ${groups.length} cells, 120 views; p95 of projection and layout: ${samples[113].toFixed(2)} ms (Node, no canvas drawing)`);
});

test("two-finger pinch and mouse wheel zoom without triggering a marker tap", () => {
    const handlers = new Map();
    const factors = [];
    const taps = [];
    const canvas = {
        clientHeight: 400,
        addEventListener(type, callback, options) { handlers.set(type, {callback, options}); },
        setPointerCapture() {},
    };
    const active = bindGlobeGestures(canvas, {
        pan: () => assert.fail("Pinching must not pan the globe"),
        magnify: factor => factors.push(factor),
        tap: (...point) => taps.push(point),
        settled: () => {},
    });
    const pointer = (type, pointerId, offsetX) => handlers.get(type).callback({
        type, pointerId, offsetX, offsetY: 50, button: 0, pointerType: "touch",
    });
    pointer("pointerdown", 1, 100);
    pointer("pointerdown", 2, 200);
    assert.ok(active());
    pointer("pointermove", 2, 250);
    pointer("pointermove", 2, 175);
    assert.deepEqual(factors, [1.5, 0.5]);
    pointer("pointerup", 2, 175);
    pointer("pointerup", 1, 100);
    assert.equal(active(), false);
    assert.deepEqual(taps, []);
    pointer("pointerdown", 3, 120);
    pointer("pointerup", 3, 120);
    assert.deepEqual(taps, [[120, 50]]);
    const wheel = handlers.get("wheel");
    assert.equal(wheel.options.passive, false);
    let prevented = 0;
    for (const deltaY of [-120, 120]) {
        wheel.callback({deltaY, deltaMode: 0, preventDefault() { prevented++; }});
    }
    assert.equal(prevented, 2);
    assert.ok(factors[2] > 1 && factors[3] < 1);
});
