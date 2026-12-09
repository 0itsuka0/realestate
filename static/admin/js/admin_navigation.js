(() => {
    const preferenceKey = "django.admin.navSidebarIsOpen";
    const defaultInitializedKey = "realestate.admin.sidebarDefaultOpen.v1";

    // Django opens the menu when no preference is stored. Migrate existing
    // browsers once so a stale "closed" value from the old UI is reset.
    try {
        if (window.localStorage.getItem(defaultInitializedKey) !== "true") {
            window.localStorage.setItem(preferenceKey, "true");
            window.localStorage.setItem(defaultInitializedKey, "true");
        }
    } catch (error) {
        // With storage unavailable, Django's own default remains open.
    }

    document.addEventListener("DOMContentLoaded", () => {
        const main = document.getElementById("main");
        const outerButton = document.getElementById("toggle-nav-sidebar");
        const innerButton = document.getElementById("toggle-nav-sidebar-inner");
        if (!main || !outerButton) {
            return;
        }

        // The inner control delegates to Django's original button so its
        // keyboard handling, state persistence and sidebar filtering stay intact.
        if (innerButton) {
            innerButton.addEventListener("click", () => outerButton.click());
        }

        const syncExpandedState = () => {
            const isExpanded = String(main.classList.contains("shifted"));
            outerButton.setAttribute("aria-expanded", isExpanded);
            if (innerButton) {
                innerButton.setAttribute("aria-expanded", isExpanded);
            }
        };

        syncExpandedState();
        const observer = new MutationObserver(syncExpandedState);
        observer.observe(main, {
            attributes: true,
            attributeFilter: ["class"],
        });
    });
})();
