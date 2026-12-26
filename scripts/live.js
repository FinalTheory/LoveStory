"use strict";

let livePhotosKitRequest;

function loadLivePhotosKit() {
    if (window.LivePhotosKit) return Promise.resolve(window.LivePhotosKit);
    livePhotosKitRequest ??= new Promise((resolve) => {
        const script = document.createElement("script");
        const deadline = setTimeout(() => finish(null), 3500);
        function finish(kit) {
            clearTimeout(deadline);
            script.onload = script.onerror = null;
            if (!kit) script.remove();
            resolve(kit);
        }
        script.src = "https://cdn.apple-livephotoskit.com/lpk/1/livephotoskit.js";
        script.referrerPolicy = "no-referrer";
        script.onload = () => finish(window.LivePhotosKit);
        script.onerror = () => finish(null);
        document.head.append(script);
    });
    return livePhotosKitRequest;
}

function initLivePhoto(frame) {
    const button = frame.querySelector(".live-trigger");
    const overlay = frame.querySelector(".live-canvas");
    const fallback = frame.querySelector(".fallback");
    let player;
    let timeout;

    function finishPlayback() {
        clearTimeout(timeout);
        player.stop();
        button.removeAttribute("aria-busy");
        overlay.hidden = true;
        frame.dataset.playback = "ended";
    }

    function useFallback() {
        if (frame.dataset.playback === "fallback") return;
        clearTimeout(timeout);
        if (player?.isPlaying) player.stop();
        frame.dataset.playback = "fallback";
        button.removeAttribute("aria-busy");
        button.hidden = true;
        overlay.hidden = true;
        fallback.hidden = false;
        fallback.play().catch(() => {});
    }

    button.addEventListener("click", async () => {
        if (frame.dataset.playback === "loading" || player?.isPlaying) return;
        frame.dataset.playback = "loading";
        button.setAttribute("aria-busy", "true");
        try {
            const kit = await loadLivePhotosKit();
            if (!kit) {
                useFallback();
                return;
            }
            if (!player) {
                player = kit.augmentElementAsPlayer(overlay);
                player.showsNativeControls = false;
                player.muted = true;
                player.playbackStyle = kit.PlaybackStyle.FULL;
                player.addEventListener("canplay", () => {
                    if (frame.dataset.playback !== "loading") return;
                    overlay.hidden = false;
                    overlay.classList.remove("loading");
                    player.updateSize();
                    if (!player.isPlaying) player.play();
                });
                player.addEventListener("error", useFallback);
                player.addEventListener("ended", finishPlayback);
                overlay.hidden = false;
                overlay.classList.add("loading");
                player.photoSrc = new URL(frame.dataset.photo, document.baseURI).href;
                player.metadataVideoSrc = new URL(frame.dataset.motion, document.baseURI).href;
                player.videoSrc = new URL(frame.dataset.video, document.baseURI).href;
            }
            overlay.hidden = false;
            if (player.canPlay) overlay.classList.remove("loading");
            timeout = setTimeout(useFallback, 7000);
            player.play();
            let lastTime = 0;
            function checkPlayback() {
                const state = frame.dataset.playback;
                if (state !== "loading" && state !== "apple") return;
                if (player.currentTime > lastTime) {
                    lastTime = player.currentTime;
                    frame.dataset.progress = lastTime.toFixed(2);
                    frame.dataset.duration = player.duration.toFixed(2);
                    clearTimeout(timeout);
                    const videoDuration = player.video?.duration;
                    const end = Number.isFinite(videoDuration)
                        ? Math.min(player.duration || videoDuration, videoDuration) : player.duration;
                    const nearEnd = end > 0 && lastTime >= end - 0.12;
                    timeout = setTimeout(nearEnd ? finishPlayback : useFallback, nearEnd ? 700 : 3500);
                    frame.dataset.playback = "apple";
                    button.removeAttribute("aria-busy");
                }
                if (state === "apple" && !player.isPlaying) {
                    finishPlayback();
                    return;
                }
                requestAnimationFrame(checkPlayback);
            }
            requestAnimationFrame(checkPlayback);
        } catch {
            useFallback();
        }
    });
}

function initLivePhotos(root) {
    root.querySelectorAll(".live-frame").forEach(initLivePhoto);
}

initLivePhotos(document);
document.addEventListener("timeline:append", (event) => initLivePhotos(event.detail));
