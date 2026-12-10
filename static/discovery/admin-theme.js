// Set the initial preference before Django's own theme switch initializes.
try {
  if (localStorage.getItem("theme") === null) localStorage.setItem("theme", "dark");
} catch {
  // The palette remains available when storage is blocked.
}
