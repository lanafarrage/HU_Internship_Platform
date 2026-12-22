document.querySelectorAll("[data-portal-back]").forEach((link) => {
    link.addEventListener("click", (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        if (!document.referrer || window.history.length < 2) return;
        const previous = new URL(document.referrer);
        if (previous.origin !== window.location.origin || previous.href === window.location.href) return;
        event.preventDefault();
        window.history.back();
    });
});
