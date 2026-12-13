/**
 * LUMOUR Startup Splash Screen Controller
 * Handles 3.0-second lifecycle cleanup and sessionStorage playback control.
 */

(() => {
    const SPLASH_DURATION_MS = 3000;
    const ROOT_CLASS = "lumour-splash-active";
    const rootEl = document.documentElement;

    function unmountSplash() {
        rootEl.classList.remove(ROOT_CLASS);
        const splashEl = document.getElementById("lumourSplash");
        if (splashEl) {
            splashEl.remove();
        }
    }

    if (!rootEl.classList.contains(ROOT_CLASS)) {
        const existingSplash = document.getElementById("lumourSplash");
        if (existingSplash) {
            existingSplash.remove();
        }
        return;
    }

    // Unmount cleanly after 3.0 seconds so underlying dashboard/site clicks are never blocked
    const timer = window.setTimeout(unmountSplash, SPLASH_DURATION_MS);

    document.addEventListener("DOMContentLoaded", () => {
        const splashEl = document.getElementById("lumourSplash");
        if (!splashEl) {
            window.clearTimeout(timer);
            rootEl.classList.remove(ROOT_CLASS);
            return;
        }

        splashEl.addEventListener("animationend", (event) => {
            if (event.animationName === "lumourOverlayFade" || event.animationName === "lumourSplashExit") {
                window.clearTimeout(timer);
                unmountSplash();
            }
        });
    });
})();
