/**
 * ParkCare GIS Admin Dashboard Interactivity
 * Renders Leaflet OpenStreetMap park/complaint markers, Chart.js analytics,
 * dynamic date-range/granularity filtering, and recent complaints table search.
 */

document.addEventListener("DOMContentLoaded", () => {
    const adminData = window.PARKCARE_ADMIN_DATA || {};

    // ------------------------------------------------------------------
    // 1. Live Complaint GIS Map (Leaflet + OpenStreetMap)
    // ------------------------------------------------------------------
    function initGisMap(elementId, gisPayload) {
        const mapEl = document.getElementById(elementId);
        if (!mapEl || typeof L === "undefined" || !gisPayload) {
            return;
        }

        const parks = gisPayload.parks || [];
        const complaints = gisPayload.complaints || [];
        const center = parks.length ? [parks[0].lat, parks[0].lng] : [40.7829, -73.9654];
        const map = L.map(elementId).setView(center, 13);

        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: "&copy; OpenStreetMap contributors",
        }).addTo(map);

        const bounds = [];

        parks.forEach((park) => {
            const point = [park.lat, park.lng];
            bounds.push(point);
            L.circleMarker(point, {
                radius: 8,
                color: "#14532d",
                fillColor: "#22c55e",
                fillOpacity: 0.85,
                weight: 2,
            })
                .addTo(map)
                .bindPopup(
                    `<strong><i class="fa-solid fa-tree"></i> ${park.name}</strong><br>` +
                    `${park.location}<br>` +
                    `Open Issues: <strong>${park.open_complaints}</strong><br>` +
                    `Cleanliness Index: <strong>${park.cleanliness_index}/100</strong>`
                );
        });

        complaints.forEach((c) => {
            const point = [c.lat, c.lng];
            bounds.push(point);

            let color = "#2563eb";
            if (c.priority === "Critical" || c.status === "Rejected") {
                color = "#dc2626";
            } else if (c.status === "Submitted" || c.status === "Pending") {
                color = "#d97706";
            } else if (c.status === "Resolved" || c.status === "Closed") {
                color = "#16a34a";
            }

            L.circleMarker(point, {
                radius: 7,
                color: "#ffffff",
                fillColor: color,
                fillOpacity: 0.92,
                weight: 2,
            })
                .addTo(map)
                .bindPopup(
                    `<strong>${c.complaint_number}</strong><br>` +
                    `${c.title}<br>` +
                    `Park: ${c.park_name}<br>` +
                    `Status: <strong>${c.status}</strong> (${c.priority})<br>` +
                    `<a href="/admin/complaints/${c.id}">View Details</a>`
                );
        });

        if (bounds.length > 1) {
            map.fitBounds(bounds, { padding: [24, 24] });
        }
    }

    initGisMap("adminDashboardMap", adminData.gisPayload);

    // ------------------------------------------------------------------
    // 2. Chart.js Analytics + Live Filter Updates
    // ------------------------------------------------------------------
    const chartInstances = {};
    const darkTickColor = "rgba(245, 244, 247, 0.62)";
    const darkGridColor = "rgba(231, 189, 100, 0.12)";
    const darkLegendColor = "#F5F4F7";

    function renderAdminCharts(chartData) {
        if (typeof Chart === "undefined" || !chartData) {
            return;
        }

        const trendCanvas = document.getElementById("dashTrendChart");
        const monthlyCanvas = document.getElementById("dashMonthlyTrendChart");
        const categoryCanvas = document.getElementById("dashCategoryChart");
        const statusCanvas = document.getElementById("dashStatusChart");
        const cleanlinessCanvas = document.getElementById("dashCleanlinessChart");
        const workerCanvas = document.getElementById("dashWorkerChart");

        Object.values(chartInstances).forEach((instance) => {
            if (instance) {
                instance.destroy();
            }
        });

        if (trendCanvas && chartData.trend) {
            chartInstances.trend = new Chart(trendCanvas, {
                type: "line",
                data: {
                    labels: chartData.trend.labels,
                    datasets: [
                        {
                            label: "Complaints",
                            data: chartData.trend.counts,
                            borderColor: "#E7BD64",
                            backgroundColor: "rgba(231, 189, 100, 0.18)",
                            pointBackgroundColor: "#F7E6C4",
                            pointBorderColor: "#0E0904",
                            fill: true,
                            tension: 0.35,
                            pointRadius: 4,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: darkTickColor }, grid: { color: darkGridColor } },
                        y: { beginAtZero: true, ticks: { precision: 0, color: darkTickColor }, grid: { color: darkGridColor } },
                    },
                },
            });
        }

        if (monthlyCanvas && chartData.monthly_trend) {
            chartInstances.monthlyTrend = new Chart(monthlyCanvas, {
                type: "line",
                data: {
                    labels: chartData.monthly_trend.labels,
                    datasets: [
                        {
                            label: "Monthly Complaints",
                            data: chartData.monthly_trend.counts,
                            borderColor: "#F7E6C4",
                            backgroundColor: "rgba(165, 110, 54, 0.22)",
                            pointBackgroundColor: "#E7BD64",
                            fill: true,
                            tension: 0.35,
                            pointRadius: 4,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: darkTickColor }, grid: { color: darkGridColor } },
                        y: { beginAtZero: true, ticks: { precision: 0, color: darkTickColor }, grid: { color: darkGridColor } },
                    },
                },
            });
        }

        if (categoryCanvas && chartData.categories) {
            chartInstances.categories = new Chart(categoryCanvas, {
                type: "bar",
                data: {
                    labels: chartData.categories.labels,
                    datasets: [
                        {
                            label: "Complaints",
                            data: chartData.categories.counts,
                            backgroundColor: "rgba(231, 189, 100, 0.86)",
                            borderColor: "#F7E6C4",
                            borderWidth: 1,
                            borderRadius: 8,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: darkTickColor }, grid: { display: false } },
                        y: { beginAtZero: true, ticks: { precision: 0, color: darkTickColor }, grid: { color: darkGridColor } },
                    },
                },
            });
        }

        if (statusCanvas && chartData.statuses) {
            chartInstances.statuses = new Chart(statusCanvas, {
                type: "doughnut",
                data: {
                    labels: chartData.statuses.labels,
                    datasets: [
                        {
                            data: chartData.statuses.counts,
                            backgroundColor: [
                                "#E7BD64",
                                "#38BDF8",
                                "#A56E36",
                                "#F7E6C4",
                                "#10B981",
                                "#94A3B8",
                                "#FB7185",
                            ],
                            borderColor: "#151210",
                            borderWidth: 2,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    cutout: "62%",
                    plugins: {
                        legend: {
                            position: "bottom",
                            labels: { color: darkLegendColor, boxWidth: 12, padding: 14 },
                        },
                    },
                },
            });
        }

        if (cleanlinessCanvas && chartData.parks) {
            chartInstances.cleanliness = new Chart(cleanlinessCanvas, {
                type: "bar",
                data: {
                    labels: chartData.parks.labels,
                    datasets: [
                        {
                            label: "Cleanliness Index",
                            data: chartData.parks.cleanliness || chartData.parks.counts,
                            backgroundColor: "rgba(247, 230, 196, 0.84)",
                            borderColor: "#E7BD64",
                            borderWidth: 1,
                            borderRadius: 8,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: darkTickColor }, grid: { display: false } },
                        y: { beginAtZero: true, max: 100, ticks: { color: darkTickColor }, grid: { color: darkGridColor } },
                    },
                },
            });
        }

        if (workerCanvas && chartData.workers) {
            chartInstances.workers = new Chart(workerCanvas, {
                type: "bar",
                data: {
                    labels: chartData.workers.labels,
                    datasets: [
                        {
                            label: "Completed Tasks",
                            data: chartData.workers.completed_counts,
                            backgroundColor: "rgba(231, 189, 100, 0.90)",
                            borderRadius: 6,
                        },
                        {
                            label: "Active Tasks",
                            data: chartData.workers.active_counts,
                            backgroundColor: "rgba(165, 110, 54, 0.86)",
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    plugins: {
                        legend: {
                            position: "bottom",
                            labels: { color: darkLegendColor, boxWidth: 12, padding: 12 },
                        },
                    },
                    scales: {
                        x: { ticks: { color: darkTickColor }, grid: { display: false } },
                        y: { beginAtZero: true, ticks: { precision: 0, color: darkTickColor }, grid: { color: darkGridColor } },
                    },
                },
            });
        }
    }

    renderAdminCharts(adminData.chartData);

    const analyticsFilterForm = document.getElementById("dashboardAnalyticsFilter");
    if (analyticsFilterForm) {
        analyticsFilterForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            const params = new URLSearchParams(new FormData(analyticsFilterForm));
            try {
                const response = await fetch(`/admin/api/analytics?${params.toString()}`);
                if (!response.ok) {
                    analyticsFilterForm.submit();
                    return;
                }
                const payload = await response.json();
                if (payload.chart_data) {
                    renderAdminCharts(payload.chart_data);
                }
            } catch {
                analyticsFilterForm.submit();
            }
        });
    }

    // ------------------------------------------------------------------
    // 3. Recent Complaints Table Search & Status Filter
    // ------------------------------------------------------------------
    const searchInput = document.getElementById("recentTableSearch");
    const statusFilter = document.getElementById("recentStatusFilter");
    const recentTable = document.getElementById("recentComplaintsTable");

    function filterRecentTable() {
        if (!recentTable) {
            return;
        }
        const q = (searchInput ? searchInput.value : "").trim().toLowerCase();
        const st = statusFilter ? statusFilter.value : "";

        recentTable.querySelectorAll("tbody tr").forEach((row) => {
            const text = row.textContent.toLowerCase();
            const rowStatus = row.getAttribute("data-status") || "";
            const matchesSearch = !q || text.includes(q);
            const matchesStatus = !st || rowStatus === st;
            row.style.display = matchesSearch && matchesStatus ? "" : "none";
        });
    }

    if (searchInput) {
        searchInput.addEventListener("input", filterRecentTable);
    }
    if (statusFilter) {
        statusFilter.addEventListener("change", filterRecentTable);
    }
});
