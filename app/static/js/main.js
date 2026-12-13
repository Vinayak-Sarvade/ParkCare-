/**
 * ParkCare Frontend Script
 * Kept modular for future interactive map, chart, and complaint UI modules.
 */

document.addEventListener("DOMContentLoaded", () => {
    // Smooth-scroll internal anchor links when present
    document.querySelectorAll('a[href^="#"]').forEach((anchor) => {
        anchor.addEventListener("click", (event) => {
            const targetId = anchor.getAttribute("href");
            if (!targetId || targetId === "#") {
                return;
            }
            const targetElement = document.querySelector(targetId);
            if (targetElement) {
                event.preventDefault();
                targetElement.scrollIntoView({ behavior: "smooth" });
            }
        });
    });

    // Toggle password visibility on login and registration forms
    document.querySelectorAll(".toggle-password").forEach((button) => {
        button.addEventListener("click", () => {
            const targetId = button.getAttribute("data-target");
            const input = targetId ? document.getElementById(targetId) : null;
            const icon = button.querySelector("i");
            if (!input) {
                return;
            }

            const showPlainText = input.type === "password";
            input.type = showPlainText ? "text" : "password";
            if (icon) {
                icon.classList.toggle("bi-eye", !showPlainText);
                icon.classList.toggle("bi-eye-slash", showPlainText);
            }
        });
    });
});
