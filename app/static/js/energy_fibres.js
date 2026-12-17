/**
 * ParkCare Energy Fibres — Glowing Gold Light Strands, Particle Wall, Bokeh & Radial Iris
 * Adapted from the Energy Fibres aesthetic for Admin, Worker & Citizen dashboards:
 * - Additive Canvas 2D ("lighter") with pre-rendered spark & bokeh offscreen sprites (< 1.5ms/frame)
 * - Right-hand sweeping golden fan strands + sparkling bead wall + soft bokeh + subtle scroll iris morph
 * - DPR capped at 1.5, pauses on visibilitychange, static fallback when canvas unavailable or reduced-motion
 */
(function () {
    "use strict";

    function createRadialSprite(size, stops) {
        var c = document.createElement("canvas");
        c.width = size;
        c.height = size;
        var gctx = c.getContext("2d");
        if (!gctx) {
            return null;
        }
        var half = size / 2;
        var grad = gctx.createRadialGradient(half, half, 0, half, half, half);
        for (var i = 0; i < stops.length; i += 1) {
            grad.addColorStop(stops[i][0], stops[i][1]);
        }
        gctx.fillStyle = grad;
        gctx.fillRect(0, 0, size, size);
        return c;
    }

    function pseudoRand(seed) {
        var x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
        return x - Math.floor(x);
    }

    function initEnergyFibres() {
        var container = document.querySelector(".pc-energy-backdrop");
        var canvas = document.getElementById("pcEnergyFibresCanvas");
        if (!container || !canvas) {
            return;
        }

        var ctx = canvas.getContext ? canvas.getContext("2d") : null;
        if (!ctx) {
            container.classList.add("pc-energy-static");
            return;
        }

        var sparkSprite = createRadialSprite(32, [
            [0.0, "rgba(255, 252, 245, 0.95)"],
            [0.25, "rgba(247, 230, 196, 0.72)"],
            [0.58, "rgba(231, 189, 100, 0.24)"],
            [1.0, "rgba(165, 110, 54, 0.0)"],
        ]);

        var bokehSprite = createRadialSprite(64, [
            [0.0, "rgba(247, 230, 196, 0.22)"],
            [0.55, "rgba(231, 189, 100, 0.14)"],
            [0.85, "rgba(165, 110, 54, 0.06)"],
            [1.0, "rgba(14, 9, 4, 0.0)"],
        ]);

        var reducedMotion =
            window.matchMedia &&
            window.matchMedia("(prefers-reduced-motion: reduce)").matches;

        var width = 0;
        var height = 0;
        var dpr = 1;

        // 56 golden energy strands fanning across the obsidian canvas
        var STRAND_COUNT = 56;
        var strands = [];
        for (var i = 0; i < STRAND_COUNT; i += 1) {
            var r1 = pseudoRand(i + 1);
            var r2 = pseudoRand(i + 101);
            var r3 = pseudoRand(i + 201);
            var r4 = pseudoRand(i + 301);
            // Snap ~50% into layered golden fan ribbons, rest organically scattered
            var angleFactor = i % 2 === 0 ? Math.round(r1 * 6) / 6 : r1;
            strands.push({
                spread: (angleFactor - 0.5) * 1.15,
                reach: 0.42 + r2 * 0.46,
                wallOffset: (r3 - 0.5) * 0.12,
                speed: 0.45 + r4 * 0.65,
                phase: r1 * Math.PI * 2,
                amp: 14 + r2 * 34,
                thickness: 0.75 + r3 * 1.45,
                bright: 0.26 + r4 * 0.44,
                hasSpark: r2 > 0.28,
            });
        }

        // 16 defocused gold bokeh spheres
        var bokehs = [];
        for (var b = 0; b < 16; b += 1) {
            bokehs.push({
                xFrac: pseudoRand(b + 501),
                yFrac: 0.08 + pseudoRand(b + 601) * 0.68,
                size: 26 + Math.pow(pseudoRand(b + 701), 2) * 86,
                speed: 0.004 + pseudoRand(b + 801) * 0.008,
                phase: pseudoRand(b + 901) * Math.PI * 2,
                alpha: 0.25 + pseudoRand(b + 951) * 0.45,
            });
        }

        function resize() {
            dpr = Math.min(window.devicePixelRatio || 1, 1.35);
            width = window.innerWidth || 1280;
            height = Math.min(window.innerHeight || 860, 920);
            canvas.width = Math.floor(width * dpr);
            canvas.height = Math.floor(height * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }

        var scrollProgress = 0;

        function drawFrame(t, elapsedIntro) {
            ctx.globalCompositeOperation = "source-over";
            ctx.clearRect(0, 0, width, height);

            // Switch to additive blending for warm gold light bloom overlap
            ctx.globalCompositeOperation = "lighter";

            // Smooth intro reveal (0.0s -> 1.6s) and gentle scroll iris blend
            var introFactor = reducedMotion ? 1.0 : Math.min(1.0, 0.25 + elapsedIntro * 0.55);
            var targetScroll = Math.min(1.0, (window.scrollY || 0) / 900);
            scrollProgress += (targetScroll - scrollProgress) * 0.08;

            // 1. Soft defocused golden bokeh discs
            if (bokehSprite) {
                for (var bi = 0; bi < bokehs.length; bi += 1) {
                    var bk = bokehs[bi];
                    var bx = ((bk.xFrac - t * bk.speed + 1.0) % 1.0) * width - bk.size * 0.5;
                    var by = height * bk.yFrac + Math.sin(t * 0.35 + bk.phase) * 14 - bk.size * 0.5;
                    ctx.globalAlpha = bk.alpha * (1 - scrollProgress * 0.35);
                    ctx.drawImage(bokehSprite, bx, by, bk.size, bk.size);
                }
            }

            // 2. Central Radial Golden Iris Halo (subtle top-center aura behind dashboard header)
            var irisX = width * (0.56 - scrollProgress * 0.06);
            var irisY = height * (0.24 - scrollProgress * 0.05);
            var irisRadius = Math.min(width, height) * (0.28 + scrollProgress * 0.14);
            if (bokehSprite) {
                ctx.globalAlpha = 0.28 + scrollProgress * 0.18;
                ctx.drawImage(
                    bokehSprite,
                    irisX - irisRadius,
                    irisY - irisRadius * 0.7,
                    irisRadius * 2,
                    irisRadius * 1.4
                );
            }

            // 3. Flowing Golden Energy Fan Strands + Glowing Particle Wall Tips
            var originX = width * 1.04;
            var originY = height * (0.44 - scrollProgress * 0.12);

            for (var si = 0; si < strands.length; si += 1) {
                var s = strands[si];
                var len = width * s.reach * introFactor;
                var endX = originX - len + s.wallOffset * width * 0.22;
                var fanTilt = s.spread * height * (0.68 - scrollProgress * 0.22);
                var waveY = Math.sin(t * s.speed + s.phase) * s.amp;
                var endY = originY + fanTilt + waveY;

                var ctrl1X = originX - len * 0.36;
                var ctrl1Y = originY + fanTilt * 0.14 + Math.cos(t * 0.55 + s.phase) * (s.amp * 0.35);
                var ctrl2X = originX - len * 0.72;
                var ctrl2Y = originY + fanTilt * 0.72 - waveY * 0.45;

                // Outer golden strand
                ctx.globalAlpha = s.bright * 0.78;
                ctx.strokeStyle = si % 3 === 0 ? "#F7E6C4" : si % 2 === 0 ? "#E7BD64" : "#A56E36";
                ctx.lineWidth = s.thickness;
                ctx.beginPath();
                ctx.moveTo(originX, originY);
                ctx.bezierCurveTo(ctrl1X, ctrl1Y, ctrl2X, ctrl2Y, endX, endY);
                ctx.stroke();

                // Particle wall luminous tip & occasional travelling bead
                if (sparkSprite && s.hasSpark) {
                    var sparkSize = (6 + s.thickness * 4.5);
                    ctx.globalAlpha = Math.min(1.0, s.bright * 1.35);
                    ctx.drawImage(sparkSprite, endX - sparkSize * 0.5, endY - sparkSize * 0.5, sparkSize, sparkSize);

                    // Travelling golden energy pulse sliding along every 3rd strand
                    if (si % 3 === 0) {
                        var u = (t * 0.24 * s.speed + s.phase) % 1.0;
                        var inv = 1 - u;
                        var px =
                            inv * inv * inv * originX +
                            3 * inv * inv * u * ctrl1X +
                            3 * inv * u * u * ctrl2X +
                            u * u * u * endX;
                        var py =
                            inv * inv * inv * originY +
                            3 * inv * inv * u * ctrl1Y +
                            3 * inv * u * u * ctrl2Y +
                            u * u * u * endY;
                        ctx.globalAlpha = 0.75 * Math.sin(u * Math.PI);
                        ctx.drawImage(sparkSprite, px - 5, py - 5, 10, 10);
                    }
                }
            }

            ctx.globalAlpha = 1.0;
            ctx.globalCompositeOperation = "source-over";
        }

        resize();
        window.addEventListener("resize", resize);

        if (reducedMotion) {
            drawFrame(1.4, 2.0);
            return;
        }

        var rafId = null;
        var start = performance.now();

        function tick(now) {
            if (document.hidden) {
                rafId = null;
                return;
            }
            var elapsed = (now - start) * 0.001;
            drawFrame(elapsed, elapsed);
            rafId = window.requestAnimationFrame(tick);
        }

        function startLoop() {
            if (rafId === null && !document.hidden) {
                rafId = window.requestAnimationFrame(tick);
            }
        }

        function stopLoop() {
            if (rafId !== null) {
                window.cancelAnimationFrame(rafId);
                rafId = null;
            }
        }

        document.addEventListener("visibilitychange", function () {
            if (document.hidden) {
                stopLoop();
            } else {
                startLoop();
            }
        });

        drawFrame(0, 0.4);
        startLoop();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initEnergyFibres);
    } else {
        initEnergyFibres();
    }
})();
