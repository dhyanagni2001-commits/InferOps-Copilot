import { test, expect } from "@playwright/test";

test("diagnoses the default OOM scenario with cited evidence", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("mode")).toContainText("demo replay");
  await page.getByRole("button", { name: "Run diagnostic" }).click();

  const diagnosis = page.getByRole("region", { name: "Diagnosis" });
  await expect(diagnosis.getByRole("heading", { level: 2 })).toContainText("OOMKilled");
  await expect(diagnosis).toContainText("high confidence");
  await expect(diagnosis.getByRole("link", { name: "status-1" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Diagnostic steps" }).getByRole("listitem").first()).toContainText("Read workload");

  const evidence = page.getByRole("region", { name: "Evidence" });
  await expect(evidence.getByRole("heading", { name: "Runbooks" })).toBeVisible();
  await expect(evidence.locator("#evidence-status-1")).toHaveAttribute("open", "");
});

test("scenario chips switch workload and service diagnosis", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Service port" }).click();
  await expect(page.getByLabel("Resource")).toHaveValue("Service");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  await expect(page.getByRole("region", { name: "Diagnosis" })).toContainText("targetPort 9999");
  await expect(page.getByRole("region", { name: "Diagnosis" }).getByText("kubectl get service broken-service")).toBeVisible();
});

test("shows API errors for an invalid token", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("API token").fill("wrong-token");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  await expect(page.getByRole("alert")).toHaveText("invalid bearer token");
});

test("explains that an unknown workload has no demo recording", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Name", { exact: true }).fill("my-app");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  await expect(page.getByRole("region", { name: "Diagnosis" })).toContainText("Not inspectable");
  await expect(page.getByRole("region", { name: "Diagnosis" })).toContainText("Recorded workloads");
});

test("uses an allowed namespace when the default is not allowed", async ({ page }) => {
  await page.route("**/api/config", route => route.fulfill({ json: { version: "x", mode: "cluster", allowed_namespaces: ["team-a", "team-b"] } }));
  await page.goto("/");
  await expect(page.getByLabel("Namespace")).toHaveValue("team-a");
  const request = page.waitForRequest("**/api/diagnose");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  expect((await request).postDataJSON().namespace).toBe("team-a");
});

test("reports a connection that closes before the result", async ({ page }) => {
  await page.route("**/api/diagnose", route => route.fulfill({
    contentType: "text/event-stream",
    body: 'event: tool_started\ndata: {"tool": "get_workload", "args": {}}\n\n',
  }));
  await page.goto("/");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  await expect(page.getByRole("alert")).toContainText("connection closed");
  await expect(page.getByRole("list", { name: "Diagnostic steps" }).getByRole("listitem")).toHaveClass("failed");
});

test("shows the AI explanation next to the rule-based diagnosis", async ({ page }) => {
  const result = {
    request_id: "r", status: "completed", mode: "demo", duration_ms: 5, evidence: [],
    diagnosis: {
      cause: "oom_killed", summary: "Container was OOMKilled.", confidence: "high", evidence_ids: [], suggested_actions: ["Raise the limit."],
      commands: [], alternatives: [], limitations: [], explanation: "The app needed more memory than allowed.",
    },
  };
  await page.route("**/api/diagnose", route => route.fulfill({
    contentType: "text/event-stream", body: `event: completed\ndata: ${JSON.stringify(result)}\n\n`,
  }));
  await page.goto("/");
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  const diagnosis = page.getByRole("region", { name: "Diagnosis" });
  await expect(diagnosis.getByRole("heading", { level: 2 })).toHaveText("Container was OOMKilled.");
  await expect(diagnosis).toContainText("AI-written");
  await expect(diagnosis).toContainText("needed more memory than allowed");
});

test("shows competing causes instead of guessing when a kill is ambiguous", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Ambiguous kill" }).click();
  await page.getByRole("button", { name: "Run diagnostic" }).click();
  const diagnosis = page.getByRole("region", { name: "Diagnosis" });
  await expect(diagnosis).toContainText("low confidence");
  await expect(diagnosis.getByRole("listitem").filter({ hasText: "Out of memory" })).toContainText("did not report OOMKilled");
  await expect(diagnosis.getByRole("listitem").filter({ hasText: "Failed health check" })).toContainText("ruled out");
});
