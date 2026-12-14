const status = document.querySelector("[data-telegram-check]");

async function refresh() {
  try {
    const response = await fetch(location.pathname, {
      headers: { "X-DealWatch-Fragment": "telegram-check" },
      signal: AbortSignal.timeout(4000),
    });
    if (!response.ok || response.redirected) return;
    const html = await response.text();
    if (html.includes("data-check-pending")) {
      setTimeout(refresh, 4000);
    } else {
      status.innerHTML = html;
    }
  } catch {
    // The manual refresh remains available when the browser cannot fetch a status.
  }
}

if (status?.querySelector("[data-check-pending]")) setTimeout(refresh, 4000);
