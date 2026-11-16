// Default: API on port 5000 of whatever host served the page (works for localhost,
// LAN clients and the Vite dev server). Override via public/config.json if needed.
export const config = {
    backendHost: `${window.location.protocol}//${window.location.hostname}:5000`
}
