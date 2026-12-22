export function getProductionMapStyleError(value: string | undefined): string | null {
  if (!value?.trim()) {
    return "VITE_MAP_STYLE_URL is required for production builds. Set it to the chosen provider's MapLibre style URL in the Cloudflare Pages build environment.";
  }

  try {
    const url = new URL(value);
    if (url.protocol !== "https:") {
      return "VITE_MAP_STYLE_URL must use HTTPS for production.";
    }
    if (!url.hostname) {
      return "VITE_MAP_STYLE_URL must be an absolute HTTPS URL.";
    }
  } catch {
    return "VITE_MAP_STYLE_URL must be an absolute HTTPS URL.";
  }

  return null;
}
