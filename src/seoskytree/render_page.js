const { chromium } = require("playwright");
const fs = require("fs");

function browserExecutable() {
  const candidates = [
    process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  ].filter(Boolean);
  return candidates.find(path => fs.existsSync(path));
}

async function main() {
  const targetUrl = process.argv[2];
  const timeoutMs = Number(process.argv[3] || "12000");
  const userAgent = process.argv[4] || "SEO-Skytree-Research";
  if (!targetUrl) {
    console.log(JSON.stringify({ ok: false, error: "missing_url" }));
    process.exit(2);
  }

  let browser;
  try {
    const executablePath = browserExecutable();
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ["--disable-dev-shm-usage", "--no-first-run"],
    });
    const context = await browser.newContext({
      userAgent,
      viewport: { width: 1365, height: 900 },
      ignoreHTTPSErrors: true,
    });
    const page = await context.newPage();
    const response = await page.goto(targetUrl, {
      waitUntil: "domcontentloaded",
      timeout: timeoutMs,
    });
    await page.waitForTimeout(1200);
    const html = await page.content();
    const title = await page.title();
    const bodyText = await page.locator("body").innerText({ timeout: 2500 }).catch(() => "");
    const finalUrl = page.url();
    console.log(JSON.stringify({
      ok: true,
      url: targetUrl,
      final_url: finalUrl,
      status_code: response ? response.status() : null,
      content_type: response ? (response.headers()["content-type"] || null) : null,
      html,
      title,
      body_text_length: bodyText.length,
    }));
  } catch (error) {
    console.log(JSON.stringify({
      ok: false,
      url: targetUrl,
      error: error && error.message ? error.message : String(error),
    }));
    process.exitCode = 1;
  } finally {
    if (browser) {
      await browser.close().catch(() => {});
    }
  }
}

main();
