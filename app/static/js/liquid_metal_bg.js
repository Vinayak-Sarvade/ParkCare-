/**
 * ParkCare Smooth 3D Liquid-Metal Hero Background (Home Page Only)
 * - GPU-only vertex wave displacement (zero CPU vertex/normal loops!)
 * - Low vertex count (~330 triangles total) & DPR <= 1.0 for buttery 60fps fill-rate
 * - Automatically falls back to compositor-thread CSS ribbons (.lm-css-wave-fallback)
 *   if WebGL uses software emulation (e.g. SwiftShader) or drops below ~30fps
 * - Static CSS fallback (.lm-static-fallback) if WebGL unavailable or reduced motion set
 */
(function () {
    "use strict";

    function isSoftwareWebGL(gl) {
        try {
            var ext = gl.getExtension("WEBGL_debug_renderer_info");
            if (!ext) {
                return false;
            }
            var rendererName = String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) || "").toLowerCase();
            return (
                rendererName.indexOf("swiftshader") !== -1 ||
                rendererName.indexOf("llvmpipe") !== -1 ||
                rendererName.indexOf("softpipe") !== -1 ||
                rendererName.indexOf("microsoft basic render") !== -1
            );
        } catch (_err) {
            return false;
        }
    }

    function initHomeLiquidMetal() {
        var stage = document.querySelector(".lm-bg-stage");
        var canvas = document.getElementById("parkcareLiquidCanvas");
        if (!stage || !canvas) {
            return;
        }

        var reducedMotion =
            window.matchMedia &&
            window.matchMedia("(prefers-reduced-motion: reduce)").matches;

        if (reducedMotion) {
            stage.classList.add("lm-static-fallback");
            return;
        }

        if (typeof window.THREE === "undefined") {
            stage.classList.add("lm-static-fallback");
            return;
        }

        var renderer;
        try {
            renderer = new window.THREE.WebGLRenderer({
                canvas: canvas,
                alpha: true,
                antialias: false,
                powerPreference: "high-performance",
                stencil: false,
                depth: false,
            });
        } catch (_err) {
            stage.classList.add("lm-static-fallback");
            return;
        }

        var gl = renderer && renderer.getContext ? renderer.getContext() : null;
        if (!gl) {
            stage.classList.add("lm-static-fallback");
            return;
        }

        // Software WebGL crawls on CPU and lags scrolling; switch to zero-lag CSS compositor waves
        if (isSoftwareWebGL(gl)) {
            renderer.dispose();
            stage.classList.add("lm-css-wave-fallback");
            return;
        }

        var THREE = window.THREE;
        var scene = new THREE.Scene();
        var camera = new THREE.PerspectiveCamera(42, 1, 0.1, 40);
        camera.position.set(0, 1.3, 10.0);
        camera.lookAt(0, -0.25, 0);

        // Ultra-cheap GPU vertex + simple analytic specular shader (zero loops, zero CPU uploads)
        var vertexShader = [
            "uniform float uTime;",
            "uniform float uPhase;",
            "uniform float uAmp;",
            "varying vec2 vUv;",
            "varying float vSlope;",
            "varying float vCrest;",
            "void main() {",
            "  vUv = uv;",
            "  vec3 p = position;",
            "  float a = p.x * 0.40 + uTime * 0.65 + uPhase;",
            "  float b = p.x * 0.72 - uTime * 0.42 + uPhase;",
            "  float dz = sin(a) * uAmp + cos(b + p.y * 0.6) * (uAmp * 0.40);",
            "  p.z += dz;",
            "  p.y += sin(p.x * 0.28 + uTime * 0.45 + uPhase) * 0.22;",
            "  vSlope = cos(a) * 0.40 * uAmp - sin(b + p.y * 0.6) * 0.72 * (uAmp * 0.40);",
            "  vCrest = dz;",
            "  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);",
            "}",
        ].join("\n");

        var fragmentShader = [
            "uniform float uAlpha;",
            "varying vec2 vUv;",
            "varying float vSlope;",
            "varying float vCrest;",
            "void main() {",
            "  float sheen = clamp(0.5 + vSlope * 1.15, 0.0, 1.0);",
            "  float highlight = sheen * sheen * sheen;",
            "  vec3 obsidian = vec3(0.02, 0.03, 0.06);",
            "  vec3 midnight = vec3(0.06, 0.10, 0.19);",
            "  vec3 silver = vec3(0.84, 0.90, 0.97);",
            "  vec3 col = mix(obsidian, midnight, smoothstep(-0.4, 0.5, vCrest));",
            "  col += silver * (highlight * 0.42);",
            "  float fadeX = smoothstep(0.0, 0.12, vUv.x) * smoothstep(1.0, 0.88, vUv.x);",
            "  float fadeY = smoothstep(0.0, 0.30, vUv.y) * smoothstep(1.0, 0.70, vUv.y);",
            "  gl_FragColor = vec4(col, fadeX * fadeY * uAlpha);",
            "}",
        ].join("\n");

        var specs = [
            { y: 1.45, z: -2.0, amp: 0.52, phase: 0.0, tilt: -0.22, alpha: 0.82 },
            { y: 0.30, z: -0.8, amp: 0.60, phase: 2.2, tilt: -0.15, alpha: 0.88 },
            { y: -0.90, z: 0.4, amp: 0.46, phase: 4.4, tilt: -0.09, alpha: 0.68 },
        ];

        var ribbons = specs.map(function (spec) {
            var geo = new THREE.PlaneGeometry(24, 2.6, 36, 2);
            var mat = new THREE.ShaderMaterial({
                vertexShader: vertexShader,
                fragmentShader: fragmentShader,
                transparent: true,
                depthWrite: false,
                side: THREE.FrontSide,
                uniforms: {
                    uTime: { value: 0.0 },
                    uPhase: { value: spec.phase },
                    uAmp: { value: spec.amp },
                    uAlpha: { value: spec.alpha },
                },
            });
            var mesh = new THREE.Mesh(geo, mat);
            mesh.position.set(0, spec.y, spec.z);
            mesh.rotation.x = spec.tilt;
            scene.add(mesh);
            return mat;
        });

        function resize() {
            var width = stage.clientWidth || window.innerWidth;
            var height = stage.clientHeight || 620;
            // DPR <= 1 keeps soft metallic waves crisp while cutting fragment GPU load sharply
            renderer.setPixelRatio(1);
            renderer.setSize(width, height, false);
            camera.aspect = width / Math.max(height, 1);
            camera.updateProjectionMatrix();
        }

        resize();
        window.addEventListener("resize", resize);

        var isVisible = true;
        var rafId = null;
        var start = performance.now();
        var prevFrame = start;
        var slowFrames = 0;
        var frameSampleCount = 0;
        var fallbackActivated = false;

        function stopLoop() {
            if (rafId !== null) {
                window.cancelAnimationFrame(rafId);
                rafId = null;
            }
        }

        function tick(now) {
            if (fallbackActivated || !isVisible || document.hidden) {
                rafId = null;
                return;
            }

            var delta = now - prevFrame;
            prevFrame = now;

            // Runtime watchdog: if browser/GPU struggles (<25fps over early frames), fall back to 60fps CSS compositor waves
            if (frameSampleCount < 18) {
                frameSampleCount += 1;
                if (delta > 40 && frameSampleCount > 2) {
                    slowFrames += 1;
                }
                if (slowFrames >= 6) {
                    fallbackActivated = true;
                    stopLoop();
                    renderer.dispose();
                    stage.classList.add("lm-css-wave-fallback");
                    return;
                }
            }

            var t = (now - start) * 0.001;
            for (var i = 0; i < ribbons.length; i += 1) {
                ribbons[i].uniforms.uTime.value = t;
            }
            renderer.render(scene, camera);
            rafId = window.requestAnimationFrame(tick);
        }

        function startLoop() {
            if (!fallbackActivated && rafId === null && isVisible && !document.hidden) {
                prevFrame = performance.now();
                rafId = window.requestAnimationFrame(tick);
            }
        }

        document.addEventListener("visibilitychange", function () {
            if (document.hidden) {
                stopLoop();
            } else {
                startLoop();
            }
        });

        if ("IntersectionObserver" in window) {
            var observer = new window.IntersectionObserver(
                function (entries) {
                    isVisible = entries[0] && entries[0].isIntersecting;
                    if (isVisible) {
                        startLoop();
                    } else {
                        stopLoop();
                    }
                },
                { threshold: 0.01 }
            );
            observer.observe(stage);
        }

        renderer.render(scene, camera);
        startLoop();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initHomeLiquidMetal);
    } else {
        initHomeLiquidMetal();
    }
})();
