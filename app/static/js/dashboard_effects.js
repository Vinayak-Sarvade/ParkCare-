/**
 * ParkCare Shared Dashboard Micro-Interactions
 * - Smooth animated KPI number counters ([data-counter])
 * - Collapsible desktop sidebar toggle ([data-sidebar-toggle])
 */
document.addEventListener("DOMContentLoaded", function () {
    "use strict";

    // 1. Desktop Collapsible Sidebar Toggle
    var shells = document.querySelectorAll(".admin-gis-shell, .citizen-shell");
    var toggleBtns = document.querySelectorAll("[data-sidebar-toggle]");
    var storageKey = "parkcare_sidebar_collapsed";

    function applySidebarState(collapsed) {
        shells.forEach(function (shell) {
            shell.classList.toggle("pc-sidebar-collapsed", collapsed);
        });
        toggleBtns.forEach(function (btn) {
            btn.setAttribute("aria-pressed", collapsed ? "true" : "false");
        });
    }

    try {
        if (window.localStorage.getItem(storageKey) === "1") {
            applySidebarState(true);
        }
    } catch (_err) {
        // Ignore storage restrictions
    }

    toggleBtns.forEach(function (btn) {
        btn.addEventListener("click", function () {
            var isCurrentlyCollapsed = shells.length > 0 && shells[0].classList.contains("pc-sidebar-collapsed");
            var nextState = !isCurrentlyCollapsed;
            applySidebarState(nextState);
            try {
                window.localStorage.setItem(storageKey, nextState ? "1" : "0");
            } catch (_err) {
                // Ignore storage restrictions
            }
        });
    });

    // 2. Smooth Hardware-Friendly Counter Animation
    var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion) {
        return;
    }

    var counters = document.querySelectorAll("[data-counter]");
    counters.forEach(function (el) {
        var rawTarget = parseFloat(el.getAttribute("data-counter"));
        if (isNaN(rawTarget) || rawTarget <= 0) {
            return;
        }
        var decimals = parseInt(el.getAttribute("data-decimals") || "0", 10);
        var suffix = el.getAttribute("data-counter-suffix") || "";
        var duration = 680;
        var startTime = null;

        function tick(timestamp) {
            if (!startTime) {
                startTime = timestamp;
            }
            var elapsed = timestamp - startTime;
            var progress = Math.min(elapsed / duration, 1);
            // Ease-out cubic for crisp settling
            var eased = 1 - Math.pow(1 - progress, 3);
            var current = rawTarget * eased;
            if (decimals > 0) {
                el.textContent = current.toFixed(decimals) + suffix;
            } else {
                el.textContent = Math.round(current) + suffix;
            }
            if (progress < 1) {
                window.requestAnimationFrame(tick);
            } else {
                el.textContent = (decimals > 0 ? rawTarget.toFixed(decimals) : String(Math.round(rawTarget))) + suffix;
            }
        }

        window.requestAnimationFrame(tick);
    });
});
