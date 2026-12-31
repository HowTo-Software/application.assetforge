import { expect, test as base, type APIRequestContext, type Page } from "@playwright/test";

export const PASSWORD = "e2e-admin-password";
export { expect };

export const PNG = {
  red: "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAATElEQVR42u3PQQ0AAAgEoNP+nTWCbzdoQE1+6wgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIHBZShQF/CY4YrwAAAABJRU5ErkJggg==",
  blue: "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAATUlEQVR42u3PQQ0AAAgEoNP+nTWFDzdoQCWTzzrPCQgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICNxbUIcBf7p/yPgAAAAASUVORK5CYII=",
};
export const picture = (name: string, color: keyof typeof PNG = "red") => ({ name, mimeType: "image/png", buffer: Buffer.from(PNG[color], "base64") });

export interface Api {
  get: <T>(path: string) => Promise<T>;
  send: <T>(method: "POST" | "PATCH" | "PUT" | "DELETE", path: string, data?: unknown) => Promise<T>;
  token: string;
}

/** The API as the administrator, to prepare what a test needs. */
export async function connect(request: APIRequestContext, username = "admin", password = PASSWORD): Promise<Api> {
  const login = await request.post("/api/v1/auth/login", { data: { username, password } });
  const token = (await login.json()).access_token as string;
  const headers = { Authorization: `Bearer ${token}` };
  const send: Api["send"] = async (method, path, data) => {
    const response = await request.fetch(`/api/v1${path}`, { method, headers, data });
    expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBeTruthy();
    return response.status() === 204 ? undefined : await response.json();
  };
  return { token, send, get: async (path) => await (await request.get(`/api/v1${path}`, { headers })).json() };
}

interface Job { id: string; status: string; asset_id: string }

/** A real generated house. */
export async function makeAsset(api: Api, name: string): Promise<string> {
  const job = await api.send<Job>("POST", "/jobs", { name, params: { category: "house", seed: 7 }, formats: ["glb"] });
  await expect.poll(async () => (await api.get<Job>(`/jobs/${job.id}`)).status, { timeout: 60_000, message: `${name} should be generated` }).toBe("succeeded");
  return job.asset_id;
}

/** A job that stays in the queue: it is scheduled for next year. */
export const makeWaitingJob = (api: Api, name: string) =>
  api.send<Job>("POST", "/jobs", { name, params: { category: "house" }, formats: ["glb"], scheduled_at: new Date(Date.now() + 365 * 86_400_000).toISOString() });

export async function signIn(page: Page, api: Api, path = "/dashboard"): Promise<void> {
  await page.addInitScript((token) => { if (!sessionStorage.getItem("signed-out")) localStorage.setItem("assetforge.token", token); }, api.token);
  await page.goto(path);
  await expect(page.getByRole("banner")).toBeVisible();
}

/**
 * Anything broken behind the screen fails the function that caused it: errors of the page, errors in the console and refused or failed requests.
 * A test that breaks something on purpose lists what it expects in `allowed`.
 */
export const test = base.extend<{ api: Api; allowed: RegExp[] }>({
  api: async ({ request }, use) => use(await connect(request)),
  allowed: [async ({ page }, use) => {
    const allowed: RegExp[] = [];
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
    page.on("console", (message) => { if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) problems.push(`console: ${message.text()}`); });
    page.on("response", (response) => { if (response.status() >= 400) problems.push(`${response.status()} ${response.request().method()} ${new URL(response.url()).pathname}`); });
    page.on("requestfailed", (request) => {
      const reason = request.failure()?.errorText ?? "";
      if (reason !== "net::ERR_ABORTED") problems.push(`${reason} ${request.method()} ${new URL(request.url()).pathname}`); // aborted = the page was left
    });
    await use(allowed);
    expect(problems.filter((problem) => !allowed.some((pattern) => pattern.test(problem)))).toEqual([]);
  }, { auto: true }],
});
