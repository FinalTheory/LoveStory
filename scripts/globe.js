"use strict";

const MAX_MARKERS = 12;
const PAGE_SIZE = 3;

function sampleRank(id) {
    let hash = 2166136261;
    for (const char of id) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
    // Mix sequential identifiers before choosing a stable representative.
    return (Math.imul(hash ^ hash >>> 16, 0x85ebca6b) ^ hash >>> 13) >>> 0;
}

function groupPlaces(places) {
    const cells = new Map();
    const ordered = places.map(place => ({place, rank: sampleRank(place.id)}))
        .sort((a, b) => a.rank - b.rank || a.place.id.localeCompare(b.place.id));
    for (const {place} of ordered) {
        const key = [Math.floor((place.lat + 90) * 4), Math.floor((place.lon + 180) * 4)].join(":");
        if (!cells.has(key)) cells.set(key, {place, members: []});
        cells.get(key).members.push(place);
    }
    return [...cells.values()];
}

function layoutMarkers(groups, project, width, height) {
    const accepted = [];
    const size = width < 460 ? 36 : 46;
    for (const group of groups) {
        const point = project(group.place);
        if (!point) continue;
        const [px, py] = point;
        if (!Number.isFinite(px) || !Number.isFinite(py) || px < 0 || py < 0 || px > width || py > height) continue;
        const tile = {
            x: Math.max(4, Math.min(width - size - 4, px + 13)),
            y: Math.max(4, Math.min(height - size - 4, py - size - 12)),
            size,
        };
        const bounds = [
            Math.min(px - 10, tile.x) - 5, Math.min(py - 10, tile.y) - 5,
            Math.max(px + 10, tile.x + size) + 5, Math.max(py + 10, tile.y + size) + 5,
        ];
        const hit = accepted.find(({bounds: other}) =>
            bounds[0] < other[2] && bounds[2] > other[0] && bounds[1] < other[3] && bounds[3] > other[1]);
        if (hit) {
            hit.groups.push(group);
            hit.count += group.members.length;
        } else if (accepted.length < MAX_MARKERS) {
            accepted.push({px, py, tile, bounds, place: group.place, count: group.members.length, groups: [group]});
        }
    }
    return accepted;
}

function bindGlobeGestures(canvas, {pan, magnify, tap, settled}) {
    const pointers = new Map();
    let pinched = false;
    function distance() {
        const [a, b] = pointers.values();
        return Math.hypot(a.x - b.x, a.y - b.y);
    }
    canvas.addEventListener("pointerdown", event => {
        if (event.button !== 0 || pointers.size >= 2 || (pointers.size && event.pointerType !== "touch")) return;
        if (!pointers.size) pinched = false;
        pointers.set(event.pointerId, {x: event.offsetX, y: event.offsetY, traveled: 0});
        pinched ||= pointers.size === 2;
        canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener("pointermove", event => {
        const point = pointers.get(event.pointerId);
        if (!point) return;
        const before = pointers.size === 2 ? distance() : 0;
        const dx = event.offsetX - point.x, dy = event.offsetY - point.y;
        point.traveled += Math.hypot(dx, dy);
        point.x = event.offsetX;
        point.y = event.offsetY;
        if (pointers.size === 2) {
            const after = distance();
            if (before > 4 && after > 4) magnify(after / before);
        } else if (point.traveled > 3) {
            pan(dx, dy);
        }
    });
    function release(event) {
        const point = pointers.get(event.pointerId);
        if (!point) return;
        pointers.delete(event.pointerId);
        if (event.type === "pointerup" && !pinched && point.traveled < 5) tap(event.offsetX, event.offsetY);
        if (!pointers.size) settled();
    }
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
        canvas.addEventListener(event, release);
    }
    canvas.addEventListener("wheel", event => {
        if (!event.deltaY) return;
        event.preventDefault();
        const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1);
        magnify(Math.exp(-Math.max(-180, Math.min(180, pixels)) * .003));
    }, {passive: false});
    return () => pointers.size > 0;
}

async function showWorld() {
    const canvas = document.querySelector("#globe");
    const context = canvas.getContext("2d");
    if (!context || !window.d3) throw new Error("Globe renderer is unavailable");
    async function read(path) {
        const response = await fetch(path);
        if (!response.ok) throw new Error("Map data is unavailable");
        return response.json();
    }
    const [land, places] = await Promise.all([read("/land.geojson"), read("/world-data.json")]);
    // Natural Earth's GeoJSON rings and d3 use opposite spherical winding.
    const polygons = land.features.flatMap(({geometry}) =>
        geometry.type === "Polygon" ? [geometry.coordinates] :
        geometry.type === "MultiPolygon" ? geometry.coordinates : []
    ).map(coordinates => {
        const polygon = {type: "Polygon", coordinates};
        return d3.geoArea(polygon) > 2 * Math.PI
            ? {type: "Polygon", coordinates: coordinates.map(ring => [...ring].reverse())} : polygon;
    });
    const earth = {type: "GeometryCollection", geometries: polygons};
    const sphere = {type: "Sphere"};
    const graticule = d3.geoGraticule().step([20, 20])();
    const projection = d3.geoOrthographic().precision(0.5).clipAngle(90);
    const path = d3.geoPath(projection, context);
    const defaultView = places.length ? [places[0].lon, places[0].lat] : [-122, 44];
    const memory = document.querySelector("#world-memory");
    const gallery = document.querySelector("#world-locations");
    const groupSize = document.querySelector("#world-group-size");
    const next = document.querySelector("#world-next");
    const groups = groupPlaces(places);
    let view = [...defaultView];
    let zoom = 1;
    let size = [0, 0];
    let selected = null;
    let selection = [];
    let photoPage = 0;
    let pending = false;
    let dots = [];
    const thumbnails = new Map();

    function thumbnail(place) {
        if (!thumbnails.has(place.id) && !gesturing()) {
            if (thumbnails.size >= 48) thumbnails.delete(thumbnails.keys().next().value);
            const image = new Image();
            image.addEventListener("load", schedule);
            image.src = place.thumbnail;
            thumbnails.set(place.id, image);
        }
        return thumbnails.get(place.id);
    }

    function renderGallery() {
        gallery.replaceChildren();
        groupSize.textContent = selection.length ? `${selection.length} shared ${selection.length === 1 ? "selection" : "selections"} here` : "";
        for (const place of selection.slice(photoPage, photoPage + PAGE_SIZE)) {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "place-button";
            button.dataset.place = place.id;
            button.setAttribute("aria-pressed", String(place.id === selected));
            const photo = document.createElement("img");
            photo.src = place.thumbnail;
            photo.alt = "";
            photo.width = photo.height = 36;
            const date = document.createElement("span");
            date.textContent = place.label;
            const coordinate = document.createElement("span");
            coordinate.className = "place-coordinate";
            coordinate.textContent = place.coordinate;
            button.append(photo, date, coordinate);
            button.addEventListener("click", () => select(place, true));
            gallery.append(button);
        }
        next.hidden = selection.length <= PAGE_SIZE;
        next.textContent = `Next selections · ${photoPage + 1}–${Math.min(photoPage + PAGE_SIZE, selection.length)} / ${selection.length}`;
    }

    function openMarker(marker, showMemory = true) {
        selection = marker.groups.flatMap(group => group.members);
        photoPage = 0;
        renderGallery();
        if (showMemory) select(marker.place, false);
    }

    next.addEventListener("click", () => {
        photoPage = (photoPage + PAGE_SIZE < selection.length) ? photoPage + PAGE_SIZE : 0;
        selected = null;
        memory.hidden = true;
        renderGallery();
        schedule();
    });

    function schedule() {
        if (pending) return;
        pending = true;
        requestAnimationFrame(() => {
            pending = false;
            draw();
        });
    }

    function drawShape(shape, fill, stroke, lineWidth = 1) {
        context.beginPath();
        path(shape);
        if (fill) {
            context.fillStyle = fill;
            context.fill();
        }
        if (stroke) {
            context.strokeStyle = stroke;
            context.lineWidth = lineWidth;
            context.stroke();
        }
    }

    function draw() {
        const [width, height] = size;
        if (!width || !height) return;
        const ratio = Math.min(devicePixelRatio || 1, 2);
        const radius = Math.min(width, height) * 0.43 * zoom;
        const x = width / 2;
        const y = height / 2;
        context.setTransform(ratio, 0, 0, ratio, 0, 0);
        context.clearRect(0, 0, width, height);
        projection.translate([x, y]).scale(radius).rotate([-view[0], -view[1]]);
        const sea = context.createRadialGradient(x - radius * 0.4, y - radius * 0.5, 0, x, y, radius * 1.15);
        sea.addColorStop(0, "#293e60");
        sea.addColorStop(1, "#121a2a");
        context.save();
        context.shadowColor = "#6276d34c";
        context.shadowBlur = 28;
        drawShape(sphere, sea, "#7785b48f");
        context.restore();
        drawShape(earth, "#647e88", "#93a8ae9c", 0.65);
        drawShape(graticule, null, "#becfeb28", 0.65);
        dots = layoutMarkers(groups, place => {
            const point = [place.lon, place.lat];
            return d3.geoDistance(view, point) < Math.PI / 2 - 0.025 ? projection(point) : null;
        }, width, height);
        if (!selection.length && dots.length) openMarker(dots[0], false);
        for (const {px, py, place, tile, count} of dots) {
            const image = thumbnail(place);
            context.beginPath();
            context.arc(px, py, place.id === selected ? 10 : 8, 0, Math.PI * 2);
            context.fillStyle = "#efbed04a";
            context.fill();
            context.beginPath();
            context.arc(px, py, 3.5, 0, Math.PI * 2);
            context.fillStyle = "#ffe0ea";
            context.fill();
            if (image?.naturalWidth) {
                context.beginPath();
                context.moveTo(px, py);
                context.lineTo(tile.x + 6, tile.y + tile.size - 6);
                context.strokeStyle = "#e9c4d7a0";
                context.lineWidth = 1;
                context.stroke();
                context.save();
                context.beginPath();
                if (context.roundRect) context.roundRect(tile.x, tile.y, tile.size, tile.size, 7);
                else context.rect(tile.x, tile.y, tile.size, tile.size);
                context.clip();
                context.drawImage(image, tile.x, tile.y, tile.size, tile.size);
                context.restore();
                context.strokeStyle = place.id === selected ? "#ffe0ea" : "#9daec9";
                context.lineWidth = place.id === selected ? 2 : 1;
                context.stroke();
            }
            if (count > 1) {
                const label = count > 999 ? "999+" : String(count);
                context.font = "600 10px system-ui";
                context.textAlign = "center";
                context.textBaseline = "middle";
                const chipWidth = Math.max(18, context.measureText(label).width + 8);
                const chipX = tile.x + tile.size - chipWidth;
                context.fillStyle = "#202a43";
                context.fillRect(chipX, tile.y + tile.size - 15, chipWidth, 15);
                context.fillStyle = "#f9dae8";
                context.fillText(label, chipX + chipWidth / 2, tile.y + tile.size - 7.5);
            }
        }
    }

    function select(place, center) {
        selected = place.id;
        if (center) view = [place.lon, place.lat];
        memory.href = place.href;
        memory.hidden = false;
        for (const button of gallery.querySelectorAll("[data-place]")) {
            button.setAttribute("aria-pressed", String(button.dataset.place === place.id));
        }
        schedule();
    }

    function rotate(dx, dy) {
        view[0] = ((view[0] + dx + 540) % 360) - 180;
        view[1] = Math.max(-85, Math.min(85, view[1] + dy));
        schedule();
    }
    function magnify(factor) {
        zoom = Math.max(0.78, Math.min(2.5, zoom * factor));
        schedule();
    }

    const gesturing = bindGlobeGestures(canvas, {
        pan: (dx, dy) => rotate(-dx * .38 / zoom, dy * .38 / zoom),
        magnify,
        tap(x, y) {
            const card = [...dots].reverse().find(({tile}) => tile &&
                x >= tile.x && x <= tile.x + tile.size &&
                y >= tile.y && y <= tile.y + tile.size);
            const dot = card || dots.find(item => Math.hypot(item.px - x, item.py - y) < 16);
            if (dot) openMarker(dot);
        },
        settled: schedule,
    });
    canvas.addEventListener("keydown", event => {
        const actions = {
            ArrowLeft: () => rotate(-12, 0), ArrowRight: () => rotate(12, 0),
            ArrowUp: () => rotate(0, 10), ArrowDown: () => rotate(0, -10),
            "+": () => magnify(1.12), "=": () => magnify(1.12), "-": () => magnify(1 / 1.12),
        };
        if (Object.hasOwn(actions, event.key)) {
            event.preventDefault();
            actions[event.key]();
        }
    });
    const actions = {
        left: () => rotate(-20, 0), right: () => rotate(20, 0),
        in: () => magnify(1.12), out: () => magnify(1 / 1.12),
        reset: () => { view = [...defaultView]; zoom = 1; schedule(); },
    };
    for (const button of document.querySelectorAll("[data-globe]")) {
        button.addEventListener("click", actions[button.dataset.globe]);
    }
    new ResizeObserver(() => {
        const {width, height} = canvas.getBoundingClientRect();
        size = [width, height];
        const ratio = Math.min(devicePixelRatio || 1, 2);
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
        schedule();
    }).observe(canvas);
}

if (typeof module !== "undefined") module.exports = {groupPlaces, layoutMarkers, bindGlobeGestures, MAX_MARKERS, PAGE_SIZE};

if (typeof document !== "undefined") showWorld().catch(() => {
    document.querySelector("#world-summary").textContent = "The globe could not load. You can still browse photos in Our Memories.";
});
