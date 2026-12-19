// Stale-build banner: the server compares web/dist with the checkout
// (GET /api/v1/build); when the build is older than the code the app says so.
import { fetchBuildStatus } from "../api/client";
import type { BuildStatus } from "../api/types";

export const BUILD_COMMAND = "npm --prefix web run build";

/** Banner text for a status answer; null when there is nothing to warn about. */
export function bannerText(status: Partial<BuildStatus> | null | undefined): string | null {
  if (!status?.stale) return null;
  return `This build is older than the code. Run ${BUILD_COMMAND} and reload.`;
}

/** Reads the status; an unreachable endpoint (vite dev, no backend) means no banner. */
export async function checkBuild(fetchStatus: () => Promise<BuildStatus> = fetchBuildStatus): Promise<string | null> {
  try {
    return bannerText(await fetchStatus());
  } catch {
    return null;
  }
}

export async function showBuildBanner(el: HTMLElement): Promise<void> {
  const text = await checkBuild();
  if (!text) return;
  el.textContent = text;
  el.hidden = false;
}
