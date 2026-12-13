/**
 * ParkCare Shared Leaflet GPS Map Module
 * Provides status-colored markers, park pins, zoom controls, current-location capture,
 * and interactive search across Citizen, Admin, and Worker maps.
 */

window.ParkCareMap = (() => {
    const STATUS_COLORS = {
        Submitted: "#d97706",
        Pending: "#d97706",
        Verified: "#0284c7",
        Assigned: "#6366f1",
        "In Progress": "#2563eb",
        Resolved: "#16a34a",
        Closed: "#14532d",
        Rejected: "#dc2626",
    };

    const STATUS_ICONS = {
        Submitted: "bi-send-fill",
        Pending: "bi-clock-fill",
        Verified: "bi-patch-check-fill",
        Assigned: "bi-person-check-fill",
        "In Progress": "bi-tools",
        Resolved: "bi-check-circle-fill",
        Closed: "bi-lock-fill",
        Rejected: "bi-x-circle-fill",
    };

    function escapeHtml(text) {
        return String(text ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function createStatusIcon(status) {
        const color = STATUS_COLORS[status] || "#2d6a4f";
        const iconClass = STATUS_ICONS[status] || "bi-geo-alt-fill";
        return L.divIcon({
            className: "parkcare-div-icon",
            html: `<div class="parkcare-pin" style="background-color: ${color};"><i class="bi ${iconClass}"></i></div>`,
            iconSize: [32, 32],
            iconAnchor: [16, 30],
            popupAnchor: [0, -26],
        });
    }

    function createParkIcon() {
        return L.divIcon({
            className: "parkcare-div-icon",
            html: `<div class="parkcare-pin parkcare-pin-park"><i class="bi bi-tree-fill"></i></div>`,
            iconSize: [30, 30],
            iconAnchor: [15, 28],
            popupAnchor: [0, -24],
        });
    }

    function initInteractiveMap(config) {
        const mapEl = document.getElementById(config.elementId);
        if (!mapEl || typeof L === "undefined") {
            return null;
        }

        const complaints = config.complaints || [];
        const parks = config.parks || [];
        const defaultCenter = config.defaultCenter || [40.7829, -73.9654];
        const map = L.map(config.elementId, { zoomControl: false }).setView(defaultCenter, 13);

        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: "&copy; OpenStreetMap contributors",
        }).addTo(map);

        const complaintLayer = L.layerGroup().addTo(map);
        const parkLayer = L.layerGroup().addTo(map);
        let userMarker = null;
        const searchableMarkers = [];
        const allBounds = [];

        parks.forEach((park) => {
            if (park.lat == null || park.lng == null) {
                return;
            }
            const point = [park.lat, park.lng];
            allBounds.push(point);
            const marker = L.marker(point, { icon: createParkIcon() })
                .addTo(parkLayer)
                .bindPopup(
                    `<div class="small">` +
                    `<strong class="text-success">${escapeHtml(park.name)}</strong><br>` +
                    `<span class="text-muted">${escapeHtml(park.location || "")}</span>` +
                    `</div>`
                );
            searchableMarkers.push({
                searchText: `${park.name} ${park.location || ""}`.toLowerCase(),
                marker,
                point,
                status: "__PARK__",
            });
        });

        function renderComplaints(statusFilter = "") {
            complaintLayer.clearLayers();
            const activeBounds = [];

            complaints.forEach((item) => {
                if (item.lat == null || item.lng == null) {
                    return;
                }
                if (statusFilter && item.status !== statusFilter) {
                    return;
                }

                const point = [item.lat, item.lng];
                activeBounds.push(point);
                if (!statusFilter) {
                    allBounds.push(point);
                }

                const popupHtml = config.renderPopup
                    ? config.renderPopup(item, escapeHtml)
                    : `<div class="small"><strong>${escapeHtml(item.complaint_number || item.display_id)}</strong><br>${escapeHtml(item.title || item.category)}</div>`;

                const marker = L.marker(point, { icon: createStatusIcon(item.status) })
                    .addTo(complaintLayer)
                    .bindPopup(popupHtml);

                searchableMarkers.push({
                    searchText: `${item.complaint_number || item.display_id || ""} ${item.title || ""} ${item.park_name || ""} ${item.category || ""} ${item.status || ""}`.toLowerCase(),
                    marker,
                    point,
                    status: item.status,
                });
            });

            if (activeBounds.length > 1) {
                map.fitBounds(activeBounds, { padding: [30, 30] });
            } else if (activeBounds.length === 1) {
                map.setView(activeBounds[0], 15);
            }
        }

        renderComplaints("");

        if (!complaints.length && allBounds.length > 1) {
            map.fitBounds(allBounds, { padding: [30, 30] });
        }

        // Custom Zoom In / Zoom Out buttons
        const zoomInBtn = config.zoomInId ? document.getElementById(config.zoomInId) : null;
        const zoomOutBtn = config.zoomOutId ? document.getElementById(config.zoomOutId) : null;
        if (zoomInBtn) {
            zoomInBtn.addEventListener("click", () => map.zoomIn());
        }
        if (zoomOutBtn) {
            zoomOutBtn.addEventListener("click", () => map.zoomOut());
        }

        // Current Location button
        const locateBtn = config.locateBtnId ? document.getElementById(config.locateBtnId) : null;
        const statusEl = config.statusTextId ? document.getElementById(config.statusTextId) : null;
        if (locateBtn) {
            locateBtn.addEventListener("click", () => {
                if (!navigator.geolocation) {
                    if (statusEl) {
                        statusEl.textContent = "Browser Geolocation is unavailable on this device.";
                    }
                    return;
                }
                if (statusEl) {
                    statusEl.textContent = "Locating your current position...";
                }
                navigator.geolocation.getCurrentPosition(
                    (pos) => {
                        const pt = [pos.coords.latitude, pos.coords.longitude];
                        if (userMarker) {
                            userMarker.setLatLng(pt);
                        } else {
                            userMarker = L.circleMarker(pt, {
                                radius: 8,
                                color: "#ffffff",
                                fillColor: "#0ea5e9",
                                fillOpacity: 1,
                                weight: 3,
                            }).addTo(map);
                        }
                        userMarker.bindPopup("<strong>Your Current Location</strong>").openPopup();
                        map.setView(pt, 15);
                        if (statusEl) {
                            statusEl.textContent = `Current location: ${pt[0].toFixed(6)}, ${pt[1].toFixed(6)}`;
                        }
                    },
                    () => {
                        if (statusEl) {
                            statusEl.textContent = "GPS permission denied or unavailable. Map remains fully usable.";
                        }
                    },
                    { enableHighAccuracy: true, timeout: 10000 }
                );
            });
        }

        // Map Search (local markers + optional OpenStreetMap Nominatim fallback)
        const searchForm = config.searchFormId ? document.getElementById(config.searchFormId) : null;
        const searchInput = config.searchInputId ? document.getElementById(config.searchInputId) : null;
        if (searchForm && searchInput) {
            searchForm.addEventListener("submit", async (event) => {
                event.preventDefault();
                const term = searchInput.value.trim().toLowerCase();
                if (!term) {
                    return;
                }

                const localMatch = searchableMarkers.find((entry) => entry.searchText.includes(term));
                if (localMatch) {
                    map.setView(localMatch.point, 16);
                    localMatch.marker.openPopup();
                    if (statusEl) {
                        statusEl.textContent = `Focused map on matching pin (${localMatch.point[0].toFixed(4)}, ${localMatch.point[1].toFixed(4)}).`;
                    }
                    return;
                }

                try {
                    const url = `https://nominatim.openstreetmap.org/search?format=json&limit=1&q=${encodeURIComponent(term)}`;
                    const resp = await fetch(url, { headers: { Accept: "application/json" } });
                    if (resp.ok) {
                        const results = await resp.json();
                        if (results && results.length) {
                            const pt = [parseFloat(results[0].lat), parseFloat(results[0].lon)];
                            map.setView(pt, 15);
                            if (statusEl) {
                                statusEl.textContent = `Centered map on "${results[0].display_name}".`;
                            }
                            return;
                        }
                    }
                } catch {
                    // Graceful offline fallback
                }

                if (statusEl) {
                    statusEl.textContent = `No matching park or complaint found for "${searchInput.value.trim()}".`;
                }
            });
        }

        // Optional status filter dropdown/buttons
        const statusFilterEl = config.statusFilterId ? document.getElementById(config.statusFilterId) : null;
        if (statusFilterEl) {
            statusFilterEl.addEventListener("change", () => {
                searchableMarkers.length = parks.length;
                renderComplaints(statusFilterEl.value);
            });
        }

        return { map, renderComplaints };
    }

    return {
        STATUS_COLORS,
        createStatusIcon,
        createParkIcon,
        initInteractiveMap,
    };
})();
