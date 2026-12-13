/**
 * ParkCare Citizen Complaint Form Interactivity
 * Handles image preview & validation, modular AI category suggestion,
 * priority suggestion, browser Geolocation + Leaflet fallback, and submit loading state.
 */

document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("complaintSubmissionForm");
    if (!form) {
        return;
    }

    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";

    const titleInput = document.getElementById("title");
    const parkSelect = document.getElementById("park_id");
    const categorySelect = document.getElementById("category");
    const descriptionInput = document.getElementById("description");
    const prioritySelect = document.getElementById("priority");

    const suggestedPriorityBadge = document.getElementById("suggestedPriorityBadge");
    const suggestedPriorityReason = document.getElementById("suggestedPriorityReason");
    const applySuggestedPriorityBtn = document.getElementById("applySuggestedPriorityBtn");

    const imageInput = document.getElementById("imageInput");
    const imageClientError = document.getElementById("imageClientError");
    const imagePreviewWrapper = document.getElementById("imagePreviewWrapper");
    const imagePreviewImg = document.getElementById("imagePreviewImg");
    const imagePreviewMeta = document.getElementById("imagePreviewMeta");
    const clearImageBtn = document.getElementById("clearImageBtn");

    const aiSuggestionMessage = document.getElementById("aiSuggestionMessage");
    const aiSuggestionActions = document.getElementById("aiSuggestionActions");
    const aiSuggestedLabel = document.getElementById("aiSuggestedLabel");
    const confirmAiCategoryBtn = document.getElementById("confirmAiCategoryBtn");
    const aiSuggestedCategoryInput = document.getElementById("aiSuggestedCategoryInput");
    const aiImageAnalysisInput = document.getElementById("aiImageAnalysisInput");
    const aiImprovedDescFlag = document.getElementById("aiImprovedDescFlag");

    const improveDescriptionBtn = document.getElementById("improveDescriptionBtn");
    const aiDescriptionCard = document.getElementById("aiDescriptionCard");
    const aiImprovedPreviewText = document.getElementById("aiImprovedPreviewText");
    const applyImprovedDescBtn = document.getElementById("applyImprovedDescBtn");
    const dismissImprovedDescBtn = document.getElementById("dismissImprovedDescBtn");

    const aiTextClassificationCard = document.getElementById("aiTextClassificationCard");
    const aiTextConfidenceBadge = document.getElementById("aiTextConfidenceBadge");
    const aiTextClassificationMsg = document.getElementById("aiTextClassificationMsg");
    const applyTextCategoryBtn = document.getElementById("applyTextCategoryBtn");

    const duplicateWarningCard = document.getElementById("duplicateWarningCard");
    const duplicateWarningList = document.getElementById("duplicateWarningList");

    const getLocationBtn = document.getElementById("getLocationBtn");
    const clearLocationBtn = document.getElementById("clearLocationBtn");
    const gpsStatusAlert = document.getElementById("gpsStatusAlert");
    const selectedLocationText = document.getElementById("selectedLocationText");
    const selectedLocationBadge = document.getElementById("selectedLocationBadge");
    const latInput = document.getElementById("latitude");
    const lngInput = document.getElementById("longitude");
    const locationNoteInput = document.getElementById("location_note");
    const reportMapSearchInput = document.getElementById("reportMapSearchInput");
    const reportMapSearchBtn = document.getElementById("reportMapSearchBtn");
    const reportMapZoomIn = document.getElementById("reportMapZoomIn");
    const reportMapZoomOut = document.getElementById("reportMapZoomOut");

    const submitBtn = document.getElementById("submitComplaintBtn");
    const submitBtnDefault = document.getElementById("submitBtnDefault");
    const submitBtnLoading = document.getElementById("submitBtnLoading");

    const ALLOWED_EXTENSIONS = ["jpg", "jpeg", "png", "webp"];
    const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
    let latestSuggestedPriority = "Medium";
    let latestAiCategory = "";
    let latestTextCategory = "";

    // ------------------------------------------------------------------
    // AI Text Classification, Description Assistant & Duplicate Detection
    // ------------------------------------------------------------------
    let nlpTimer = null;

    async function refreshTextClassificationAndDuplicates() {
        const title = titleInput ? titleInput.value.trim() : "";
        const description = descriptionInput ? descriptionInput.value.trim() : "";
        if ((title + description).length < 6) {
            if (aiTextClassificationCard) aiTextClassificationCard.classList.add("d-none");
            if (duplicateWarningCard) duplicateWarningCard.classList.add("d-none");
            return;
        }

        try {
            const clsResp = await fetch("/citizen/api/classify-text", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
                body: JSON.stringify({ title, description }),
            });
            if (clsResp.ok) {
                const cls = await clsResp.json();
                if (cls.suggested_category && aiTextClassificationCard) {
                    latestTextCategory = cls.suggested_category;
                    aiTextConfidenceBadge.textContent = `AI Suggested (${cls.confidence_label || "Medium"})`;
                    aiTextClassificationMsg.textContent = cls.message;
                    aiTextClassificationCard.classList.remove("d-none");
                }
            }
        } catch {
            // Non-blocking fallback
        }

        try {
            const dupResp = await fetch("/citizen/api/check-duplicates", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
                body: JSON.stringify({
                    title,
                    description,
                    park_id: parkSelect ? parkSelect.value : "",
                    latitude: latInput ? latInput.value : "",
                    longitude: lngInput ? lngInput.value : "",
                }),
            });
            if (dupResp.ok && duplicateWarningCard && duplicateWarningList) {
                const dupData = await dupResp.json();
                if (dupData.duplicates && dupData.duplicates.length) {
                    duplicateWarningList.innerHTML = "";
                    dupData.duplicates.forEach((d) => {
                        const li = document.createElement("li");
                        li.textContent = `${d.complaint_number}: "${d.title}" (${d.status} — ${d.reason})`;
                        duplicateWarningList.appendChild(li);
                    });
                    duplicateWarningCard.classList.remove("d-none");
                } else {
                    duplicateWarningCard.classList.add("d-none");
                }
            }
        } catch {
            // Non-blocking fallback
        }
    }

    function scheduleNlpChecks() {
        clearTimeout(nlpTimer);
        nlpTimer = setTimeout(refreshTextClassificationAndDuplicates, 350);
    }

    [titleInput, descriptionInput, parkSelect].forEach((el) => {
        if (el) {
            el.addEventListener("input", scheduleNlpChecks);
            el.addEventListener("change", scheduleNlpChecks);
        }
    });

    if (applyTextCategoryBtn) {
        applyTextCategoryBtn.addEventListener("click", () => {
            if (latestTextCategory && categorySelect) {
                categorySelect.value = latestTextCategory;
                if (aiSuggestedCategoryInput) {
                    aiSuggestedCategoryInput.value = latestTextCategory;
                }
                schedulePriorityRefresh();
            }
        });
    }

    if (improveDescriptionBtn) {
        improveDescriptionBtn.addEventListener("click", async () => {
            const draft = descriptionInput ? descriptionInput.value.trim() : "";
            if (draft.length < 5) {
                if (aiDescriptionCard && aiImprovedPreviewText) {
                    aiImprovedPreviewText.textContent = "Please write a short draft (at least 5 characters) first.";
                    aiDescriptionCard.classList.remove("d-none");
                }
                return;
            }
            improveDescriptionBtn.disabled = true;
            try {
                const resp = await fetch("/citizen/api/improve-description", {
                    method: "POST",
                    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
                    body: JSON.stringify({
                        title: titleInput ? titleInput.value : "",
                        description: draft,
                        category: categorySelect ? categorySelect.value : "",
                        park_id: parkSelect ? parkSelect.value : "",
                    }),
                });
                const data = await resp.json();
                if (aiImprovedPreviewText && aiDescriptionCard) {
                    aiImprovedPreviewText.textContent = data.improved_description || data.message;
                    aiDescriptionCard.classList.remove("d-none");
                }
            } catch {
                // Keep manual description intact
            } finally {
                improveDescriptionBtn.disabled = false;
            }
        });
    }

    if (applyImprovedDescBtn) {
        applyImprovedDescBtn.addEventListener("click", () => {
            if (aiImprovedPreviewText && descriptionInput && aiImprovedPreviewText.textContent.trim()) {
                descriptionInput.value = aiImprovedPreviewText.textContent.trim();
                if (aiImprovedDescFlag) aiImprovedDescFlag.value = "1";
                aiDescriptionCard.classList.add("d-none");
                schedulePriorityRefresh();
                scheduleNlpChecks();
            }
        });
    }

    if (dismissImprovedDescBtn && aiDescriptionCard) {
        dismissImprovedDescBtn.addEventListener("click", () => {
            aiDescriptionCard.classList.add("d-none");
        });
    }

    // ------------------------------------------------------------------
    // Priority Suggestion
    // ------------------------------------------------------------------
    let priorityTimer = null;
    async function refreshPrioritySuggestion() {
        try {
            const response = await fetch("/citizen/api/suggest-priority", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken,
                },
                body: JSON.stringify({
                    category: categorySelect.value,
                    title: titleInput.value,
                    description: descriptionInput.value,
                }),
            });
            if (!response.ok) {
                return;
            }
            const data = await response.json();
            if (data.suggested_priority) {
                latestSuggestedPriority = data.suggested_priority;
                suggestedPriorityBadge.textContent = data.suggested_priority;
                suggestedPriorityBadge.className = `badge priority-badge priority-${data.suggested_priority.toLowerCase()}`;
                suggestedPriorityReason.textContent = data.reason;
            }
        } catch {
            // Keep form functional even if background suggestion fails
        }
    }

    function schedulePriorityRefresh() {
        clearTimeout(priorityTimer);
        priorityTimer = setTimeout(refreshPrioritySuggestion, 250);
    }

    [categorySelect, titleInput, descriptionInput].forEach((el) => {
        if (el) {
            el.addEventListener("change", schedulePriorityRefresh);
            el.addEventListener("input", schedulePriorityRefresh);
        }
    });

    if (applySuggestedPriorityBtn) {
        applySuggestedPriorityBtn.addEventListener("click", () => {
            prioritySelect.value = latestSuggestedPriority;
        });
    }

    // ------------------------------------------------------------------
    // Photo Upload Preview & AI Category Suggestion
    // ------------------------------------------------------------------
    function resetImagePreview(clearInput = true) {
        if (clearInput && imageInput) {
            imageInput.value = "";
        }
        imagePreviewWrapper.classList.add("d-none");
        imagePreviewImg.src = "";
        imagePreviewMeta.textContent = "";
        aiSuggestionActions.classList.add("d-none");
        aiSuggestedCategoryInput.value = "";
        latestAiCategory = "";
    }

    function showImageError(message) {
        imageClientError.textContent = message;
        imageClientError.classList.remove("d-none");
    }

    function clearImageError() {
        imageClientError.textContent = "";
        imageClientError.classList.add("d-none");
    }

    async function requestAiSuggestion(file) {
        aiSuggestionMessage.textContent = "Checking AI category suggestion...";
        aiSuggestionActions.classList.add("d-none");

        const formData = new FormData();
        formData.append("image", file);

        try {
            const response = await fetch("/citizen/api/suggest-category", {
                method: "POST",
                headers: {
                    "X-CSRFToken": csrfToken,
                },
                body: formData,
            });
            const data = await response.json();
            aiSuggestionMessage.textContent = data.message || "Please choose the complaint category manually.";

            if (response.ok && data.available && data.suggested_category) {
                latestAiCategory = data.suggested_category;
                aiSuggestedCategoryInput.value = data.suggested_category;
                if (aiImageAnalysisInput && data.visible_issue) {
                    aiImageAnalysisInput.value = data.visible_issue;
                }
                aiSuggestedLabel.textContent = `Suggested: ${data.suggested_category}`;
                aiSuggestionActions.classList.remove("d-none");
            }
        } catch {
            aiSuggestionMessage.textContent = "Could not reach AI category service. Please select the category manually.";
        }
    }

    if (imageInput) {
        imageInput.addEventListener("change", () => {
            clearImageError();
            const file = imageInput.files && imageInput.files[0];
            if (!file) {
                resetImagePreview(false);
                return;
            }

            const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
            if (!ALLOWED_EXTENSIONS.includes(ext)) {
                resetImagePreview(true);
                showImageError("Invalid image format. Please choose a JPG, JPEG, PNG, or WEBP file.");
                return;
            }

            if (file.size > MAX_IMAGE_BYTES) {
                resetImageError(true);
                showImageError("Image exceeds the 5 MB maximum upload limit.");
                return;
            }

            const reader = new FileReader();
            reader.onload = (event) => {
                imagePreviewImg.src = event.target.result;
                const kbSize = Math.round(file.size / 1024);
                imagePreviewMeta.textContent = `${file.name} (${kbSize} KB)`;
                imagePreviewWrapper.classList.remove("d-none");
            };
            reader.readAsDataURL(file);

            requestAiSuggestion(file);
        });
    }

    if (clearImageBtn) {
        clearImageBtn.addEventListener("click", () => {
            clearImageError();
            resetImagePreview(true);
        });
    }

    if (confirmAiCategoryBtn) {
        confirmAiCategoryBtn.addEventListener("click", () => {
            if (latestAiCategory) {
                categorySelect.value = latestAiCategory;
                schedulePriorityRefresh();
            }
        });
    }

    // ------------------------------------------------------------------
    // GPS Geolocation & Interactive Mini-Map Fallback
    // ------------------------------------------------------------------
    let miniMap = null;
    let pinMarker = null;

    function syncLocationPreview() {
        if (!selectedLocationText || !selectedLocationBadge) {
            return;
        }
        const lat = parseFloat(latInput.value);
        const lng = parseFloat(lngInput.value);
        const note = locationNoteInput ? locationNoteInput.value.trim() : "";

        if (!Number.isNaN(lat) && !Number.isNaN(lng)) {
            selectedLocationText.textContent = note
                ? `${lat.toFixed(6)}, ${lng.toFixed(6)} (${note})`
                : `${lat.toFixed(6)}, ${lng.toFixed(6)}`;
            selectedLocationBadge.className = "badge bg-success-subtle text-success";
            selectedLocationBadge.textContent = "Ready";
        } else if (note) {
            selectedLocationText.textContent = note;
            selectedLocationBadge.className = "badge bg-info-subtle text-info-emphasis";
            selectedLocationBadge.textContent = "Landmark Only";
        } else {
            selectedLocationText.textContent = "None selected yet (optional)";
            selectedLocationBadge.className = "badge bg-secondary-subtle text-secondary";
            selectedLocationBadge.textContent = "Optional";
        }
    }

    function updateMapPin(lat, lng, statusText) {
        latInput.value = Number(lat).toFixed(6);
        lngInput.value = Number(lng).toFixed(6);
        syncLocationPreview();

        if (statusText) {
            gpsStatusAlert.className = "alert alert-success small py-2 mb-3";
            gpsStatusAlert.textContent = statusText;
        }

        if (miniMap && typeof L !== "undefined") {
            const point = [Number(lat), Number(lng)];
            if (pinMarker) {
                pinMarker.setLatLng(point);
            } else {
                pinMarker = L.marker(point, { draggable: true }).addTo(miniMap);
                pinMarker.on("dragend", () => {
                    const pos = pinMarker.getLatLng();
                    updateMapPin(
                        pos.lat,
                        pos.lng,
                        `Pin adjusted manually (${pos.lat.toFixed(6)}, ${pos.lng.toFixed(6)}).`
                    );
                });
            }
            miniMap.setView(point, 16);
        }
    }

    const miniMapElement = document.getElementById("reportMiniMap");
    if (miniMapElement && typeof L !== "undefined") {
        const initLat = parseFloat(latInput.value) || 40.7829;
        const initLng = parseFloat(lngInput.value) || -73.9654;
        miniMap = L.map("reportMiniMap", { zoomControl: false }).setView([initLat, initLng], 13);

        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: "&copy; OpenStreetMap",
        }).addTo(miniMap);

        if (latInput.value && lngInput.value) {
            updateMapPin(initLat, initLng, "");
        }

        miniMap.on("click", (event) => {
            updateMapPin(
                event.latlng.lat,
                event.latlng.lng,
                `Location pinned manually on map (${event.latlng.lat.toFixed(6)}, ${event.latlng.lng.toFixed(6)}).`
            );
        });
    }

    if (reportMapZoomIn) {
        reportMapZoomIn.addEventListener("click", () => miniMap && miniMap.zoomIn());
    }
    if (reportMapZoomOut) {
        reportMapZoomOut.addEventListener("click", () => miniMap && miniMap.zoomOut());
    }

    if (reportMapSearchBtn && reportMapSearchInput) {
        reportMapSearchBtn.addEventListener("click", async () => {
            const q = reportMapSearchInput.value.trim().toLowerCase();
            if (!q) {
                return;
            }
            if (parkSelect) {
                const matchedOpt = Array.from(parkSelect.options).find((opt) =>
                    opt.text.toLowerCase().includes(q)
                );
                if (matchedOpt && matchedOpt.value) {
                    const pLat = parseFloat(matchedOpt.getAttribute("data-lat"));
                    const pLng = parseFloat(matchedOpt.getAttribute("data-lng"));
                    if (!Number.isNaN(pLat) && !Number.isNaN(pLng)) {
                        updateMapPin(pLat, pLng, `Centered on ${matchedOpt.text.trim()}.`);
                        return;
                    }
                }
            }
            try {
                const resp = await fetch(
                    `https://nominatim.openstreetmap.org/search?format=json&limit=1&q=${encodeURIComponent(q)}`
                );
                if (resp.ok) {
                    const data = await resp.json();
                    if (data && data.length) {
                        updateMapPin(
                            parseFloat(data[0].lat),
                            parseFloat(data[0].lon),
                            `Located "${data[0].display_name}".`
                        );
                        return;
                    }
                }
            } catch {
                // Offline fallback
            }
            gpsStatusAlert.className = "alert alert-warning small py-2 mb-3";
            gpsStatusAlert.textContent = `Could not find "${reportMapSearchInput.value.trim()}". Click the map to drop a pin manually.`;
        });
    }

    if (clearLocationBtn) {
        clearLocationBtn.addEventListener("click", () => {
            latInput.value = "";
            lngInput.value = "";
            if (pinMarker && miniMap) {
                miniMap.removeLayer(pinMarker);
                pinMarker = null;
            }
            gpsStatusAlert.className = "alert alert-light border small py-2 mb-3";
            gpsStatusAlert.textContent = "GPS coordinates cleared. You may still submit without GPS.";
            syncLocationPreview();
        });
    }

    [latInput, lngInput, locationNoteInput].forEach((el) => {
        if (el) {
            el.addEventListener("input", syncLocationPreview);
        }
    });
    syncLocationPreview();

    if (parkSelect) {
        parkSelect.addEventListener("change", () => {
            const selectedOption = parkSelect.options[parkSelect.selectedIndex];
            const parkLat = selectedOption ? parseFloat(selectedOption.getAttribute("data-lat")) : NaN;
            const parkLng = selectedOption ? parseFloat(selectedOption.getAttribute("data-lng")) : NaN;
            if (miniMap && !Number.isNaN(parkLat) && !Number.isNaN(parkLng) && !latInput.value) {
                miniMap.setView([parkLat, parkLng], 15);
            }
        });
    }

    if (getLocationBtn) {
        getLocationBtn.addEventListener("click", () => {
            if (!navigator.geolocation) {
                gpsStatusAlert.className = "alert alert-warning small py-2 mb-3";
                gpsStatusAlert.textContent =
                    "Browser Geolocation is not supported. You can pin a spot on the map or submit without GPS.";
                return;
            }

            gpsStatusAlert.className = "alert alert-info small py-2 mb-3";
            gpsStatusAlert.textContent = "Capturing your GPS coordinates...";

            navigator.geolocation.getCurrentPosition(
                (position) => {
                    updateMapPin(
                        position.coords.latitude,
                        position.coords.longitude,
                        `GPS captured (${position.coords.latitude.toFixed(6)}, ${position.coords.longitude.toFixed(6)}).`
                    );
                },
                () => {
                    gpsStatusAlert.className = "alert alert-warning small py-2 mb-3";
                    gpsStatusAlert.textContent =
                        "GPS permission was denied or unavailable. You can click the map, enter a location note, or submit without coordinates.";
                },
                { enableHighAccuracy: true, timeout: 10000 }
            );
        });
    }

    // ------------------------------------------------------------------
    // Loading State on Form Submit
    // ------------------------------------------------------------------
    form.addEventListener("submit", () => {
        if (submitBtn) {
            submitBtn.disabled = true;
        }
        if (submitBtnDefault && submitBtnLoading) {
            submitBtnDefault.classList.add("d-none");
            submitBtnLoading.classList.remove("d-none");
        }
    });
});
