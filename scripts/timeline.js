"use strict";

const timeline = document.querySelector(".timeline");
const pagination = document.querySelector(".timeline-pagination");

async function findLinkedMemory() {
    const id = window.location.hash.slice(1);
    if (!id.startsWith("memory-") || document.getElementById(id)) return;

    try {
        const response = await fetch("/memory-pages.json");
        if (!response.ok) return;
        const pages = await response.json();
        const path = pages[id];
        if (path && path !== location.pathname && location.hash === "#" + id
            && !document.getElementById(id)) {
            location.replace(path + "#" + id);
        }
    } catch {
        // The pagination links remain available if the lookup fails.
    }
}

if (timeline && pagination) {
    findLinkedMemory();
    window.addEventListener("hashchange", findLinkedMemory);

    const next = pagination.querySelector('[rel="next"]');
    if (next) {
        const status = pagination.querySelector(".timeline-status");
        let loading = false;
        let navigateNormally = false;
        const observer = "IntersectionObserver" in window
            ? new IntersectionObserver((entries) => {
                if (entries.some((entry) => entry.isIntersecting)) loadMore(false);
            }, {rootMargin: "0px 0px 600px 0px"})
            : null;

        async function loadMore(fromClick) {
            if (loading || navigateNormally) return;
            loading = true;
            observer?.unobserve(next);
            next.setAttribute("aria-busy", "true");
            status.textContent = "正在加载回忆…";
            try {
                const response = await fetch(next.href);
                if (!response.ok) throw new Error("Could not load memories");
                const page = new DOMParser().parseFromString(await response.text(), "text/html");
                const batch = page.querySelector(".timeline");
                if (!batch || batch.dataset.revision !== timeline.dataset.revision) {
                    navigateNormally = true;
                    next.href = "/";
                    next.textContent = "打开最新时间线";
                    status.textContent = "时间线已更新。";
                    return;
                }

                const first = batch.firstElementChild;
                document.dispatchEvent(new CustomEvent("timeline:append", {detail: batch}));
                timeline.append(...batch.children);
                const following = page.querySelector('.timeline-pagination [rel="next"]');
                if (following) {
                    next.href = following.getAttribute("href");
                    observer?.observe(next);
                } else {
                    next.remove();
                }
                if (fromClick && first) {
                    first.tabIndex = -1;
                    first.focus();
                }
                status.textContent = "";
            } catch {
                navigateNormally = true;
                status.textContent = "暂时无法自动加载。";
                next.textContent = "打开下一批回忆";
            } finally {
                next.removeAttribute("aria-busy");
                loading = false;
            }
        }

        next.addEventListener("click", (event) => {
            if (navigateNormally || event.button !== 0 || event.metaKey || event.ctrlKey
                || event.shiftKey || event.altKey) return;
            event.preventDefault();
            loadMore(true);
        });
        observer?.observe(next);
    }
}
