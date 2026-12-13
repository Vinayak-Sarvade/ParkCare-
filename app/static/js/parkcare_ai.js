/**
 * ParkCare AI – Your Smart Green Assistant
 * Handles multi-turn session history, typing indicator, suggested prompts,
 * clear conversation, and both floating widget and full-page views.
 */

document.addEventListener("DOMContentLoaded", () => {
    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";

    function setupChatInstance(ids) {
        const form = document.getElementById(ids.formId);
        const input = document.getElementById(ids.inputId);
        const sendBtn = document.getElementById(ids.sendBtnId);
        const messagesBox = document.getElementById(ids.messagesId);
        const typingEl = document.getElementById(ids.typingId);
        const clearBtn = document.getElementById(ids.clearBtnId);
        const statusText = document.getElementById(ids.statusTextId);
        const statusBadge = ids.statusBadgeId ? document.getElementById(ids.statusBadgeId) : null;
        const chips = document.querySelectorAll(ids.chipSelector);

        if (!form || !input || !messagesBox) {
            return null;
        }

        function renderEmptyGreeting() {
            const greeting = document.createElement("div");
            greeting.className = "parkcare-ai-bubble parkcare-ai-bubble-bot me-auto";
            greeting.textContent =
                "Hello! I'm ParkCare AI – Your Smart Green Assistant. Ask me anything about public parks, trees, sustainability, waste management, ParkCare tracking, or general questions.";
            messagesBox.appendChild(greeting);
        }

        function appendBubble(role, text, isError = false) {
            const bubble = document.createElement("div");
            if (isError) {
                bubble.className = "parkcare-ai-bubble parkcare-ai-bubble-error me-auto";
            } else if (role === "user") {
                bubble.className = "parkcare-ai-bubble parkcare-ai-bubble-user ms-auto";
            } else {
                bubble.className = "parkcare-ai-bubble parkcare-ai-bubble-bot me-auto";
            }
            bubble.textContent = text;
            messagesBox.appendChild(bubble);
            messagesBox.scrollTop = messagesBox.scrollHeight;
        }

        function renderHistory(messages) {
            messagesBox.innerHTML = "";
            if (!messages || !messages.length) {
                renderEmptyGreeting();
                return;
            }
            messages.forEach((m) => appendBubble(m.role, m.content));
        }

        async function loadStatusAndHistory() {
            try {
                const [statusResp, histResp] = await Promise.all([
                    fetch("/api/parkcare-ai/status"),
                    fetch("/api/parkcare-ai/history"),
                ]);
                if (statusResp.ok && statusText) {
                    const st = await statusResp.json();
                    if (st.configured) {
                        const label = st.provider === "gemini"
                            ? "Connected to Google Gemini AI"
                            : `Connected (${(st.provider || "AI").toUpperCase()})`;
                        statusText.textContent = label;
                        if (statusBadge) {
                            statusBadge.className = "badge bg-success-subtle text-forest";
                            statusBadge.textContent = "Live AI Ready";
                        }
                    } else {
                        statusText.textContent = "Add GEMINI_API_KEY to .env and restart Flask to enable AI replies";
                        if (statusBadge) {
                            statusBadge.className = "badge bg-warning-subtle text-warning-emphasis";
                            statusBadge.textContent = "Setup Needed";
                        }
                    }
                }
                if (histResp.ok) {
                    const h = await histResp.json();
                    renderHistory(h.messages || []);
                }
            } catch {
                renderEmptyGreeting();
            }
        }

        async function sendMessage(text) {
            const trimmed = text.trim();
            if (!trimmed) {
                return;
            }
            appendBubble("user", trimmed);
            input.value = "";
            input.disabled = true;
            if (sendBtn) sendBtn.disabled = true;
            if (typingEl) typingEl.classList.remove("d-none");
            messagesBox.scrollTop = messagesBox.scrollHeight;

            try {
                const resp = await fetch("/api/parkcare-ai/chat", {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": csrfToken,
                    },
                    body: JSON.stringify({ message: trimmed }),
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    appendBubble("assistant", data.reply);
                } else {
                    appendBubble(
                        "assistant",
                        data.reply || data.error || "ParkCare AI could not answer right now.",
                        true
                    );
                }
            } catch {
                appendBubble("assistant", "Network error while contacting ParkCare AI.", true);
            } finally {
                if (typingEl) typingEl.classList.add("d-none");
                input.disabled = false;
                if (sendBtn) sendBtn.disabled = false;
                input.focus();
            }
        }

        form.addEventListener("submit", (event) => {
            event.preventDefault();
            sendMessage(input.value);
        });

        chips.forEach((chip) => {
            chip.addEventListener("click", () => {
                const prompt = chip.getAttribute("data-prompt") || "";
                sendMessage(prompt);
            });
        });

        if (clearBtn) {
            clearBtn.addEventListener("click", async () => {
                try {
                    await fetch("/api/parkcare-ai/clear", {
                        method: "POST",
                        headers: { "X-CSRFToken": csrfToken },
                    });
                } catch {
                    // Reset UI cleanly anyway
                }
                renderHistory([]);
            });
        }

        loadStatusAndHistory();
        return { loadStatusAndHistory };
    }

    // 1. Floating Widget Setup (hidden on full /parkcare-ai page to avoid duplicate chatboxes)
    const widgetRoot = document.getElementById("parkcareAiWidgetRoot");
    const pageRoot = document.getElementById("parkcareAiPageRoot");
    if (widgetRoot && pageRoot) {
        widgetRoot.classList.add("d-none");
    } else if (widgetRoot) {
        const toggleBtn = document.getElementById("parkcareAiToggleBtn");
        const closeBtn = document.getElementById("parkcareAiCloseBtn");
        const panel = document.getElementById("parkcareAiPanel");

        const widgetController = setupChatInstance({
            formId: "parkcareAiForm",
            inputId: "parkcareAiInput",
            sendBtnId: "parkcareAiSendBtn",
            messagesId: "parkcareAiMessages",
            typingId: "parkcareAiTyping",
            clearBtnId: "parkcareAiClearBtn",
            statusTextId: "parkcareAiStatusText",
            statusBadgeId: "parkcareAiStatusBadge",
            chipSelector: ".parkcare-ai-chip",
        });

        if (toggleBtn && panel) {
            toggleBtn.addEventListener("click", () => {
                panel.classList.toggle("d-none");
                if (!panel.classList.contains("d-none")) {
                    if (widgetController) widgetController.loadStatusAndHistory();
                    const inp = document.getElementById("parkcareAiInput");
                    if (inp) inp.focus();
                }
            });
        }
        if (closeBtn && panel) {
            closeBtn.addEventListener("click", () => panel.classList.add("d-none"));
        }
    }

    // 2. Full-Page /parkcare-ai Setup
    if (pageRoot) {
        setupChatInstance({
            formId: "parkcareAiPageForm",
            inputId: "parkcareAiPageInput",
            sendBtnId: "parkcareAiPageSendBtn",
            messagesId: "parkcareAiPageMessages",
            typingId: "parkcareAiPageTyping",
            clearBtnId: "parkcareAiPageClearBtn",
            statusTextId: "parkcareAiPageStatusText",
            statusBadgeId: "parkcareAiPageStatusBadge",
            chipSelector: ".parkcare-ai-page-chip",
        });
    }
});
