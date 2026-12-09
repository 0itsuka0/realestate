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

    // Django updates aria-expanded on the nav element. Mirror that state on
    // the actual button so assistive technology announces the toggle correctly.
    document.addEventListener("DOMContentLoaded", () => {
        const main = document.getElementById("main");
        const button = document.getElementById("toggle-nav-sidebar");
        if (!main || !button) {
            return;
        }

        const syncExpandedState = () => {
            button.setAttribute(
                "aria-expanded",
                String(main.classList.contains("shifted")),
            );
        };

        syncExpandedState();
        const observer = new MutationObserver(syncExpandedState);
        observer.observe(main, {
            attributes: true,
            attributeFilter: ["class"],
        });
    });
})();
