// Back/forward button safety.
// Browsers can restore a page from memory ("back/forward cache") without asking
// the server. For signed-in pages that would show private data after logout, and
// for the login page it would show the form to someone already signed in.
// Reloading makes the server decide: dashboard, login page, or the page itself.
window.addEventListener("pageshow", function (event) {
  if (event.persisted) {
    window.location.reload();
  }
});
