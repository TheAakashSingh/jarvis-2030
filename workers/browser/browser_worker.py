"""Runs inside the browser worker container. Reads /in/job.json, writes evidence to /out.

Every request is checked against the domain allowlist in the page (defence in depth); the
network-level control is the egress proxy, which is the only thing this container can reach.
Page content is untrusted data: it is returned as text and never interpreted.
"""
import fnmatch
import json
import os
import sys
import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

JOB_PATH = "/in/job.json"
OUT = "/out"
MAX_REQUEST_LOG = 500


def allowed(host: str, patterns: list[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(
        host == pattern or (pattern.startswith("*.") and fnmatch.fnmatch(host, pattern))
        for pattern in patterns
    )


def main() -> int:
    job = json.load(open(JOB_PATH, encoding="utf-8"))
    patterns = [item.lower() for item in job["allowed_domains"]]
    schemes = set(job.get("allowed_schemes", ["https"]))
    timeout = int(job.get("timeout_ms", 20000))
    log: list[dict] = []
    result: dict = {"ok": False, "op": job["op"], "url": job["url"]}

    def record(entry: dict) -> None:
        if len(log) < MAX_REQUEST_LOG:
            log.append(entry)

    def route(route_, request) -> None:  # noqa: ANN001
        parts = urlsplit(request.url)
        if parts.scheme in {"data", "blob", "about"}:
            route_.continue_()
            return
        host = parts.hostname
        if parts.scheme not in schemes or not host or not allowed(host, patterns):
            record({"url": request.url[:300], "method": request.method, "blocked": True})
            route_.abort("blockedbyclient")
            return
        record({"url": request.url[:300], "method": request.method, "blocked": False,
                "post_bytes": len(request.post_data_buffer or b"")})
        route_.continue_()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            proxy={"server": os.environ["PROXY_URL"]},
            args=["--no-sandbox", "--disable-gpu", "--disable-extensions",
                  "--disable-background-networking"],
        )
        context = browser.new_context(accept_downloads=False, service_workers="block",
                                      viewport={"width": 1280, "height": 800})
        context.route("**/*", route)
        page = context.new_page()
        page.set_default_timeout(timeout)
        page.on("dialog", lambda dialog: dialog.dismiss())
        try:
            response = page.goto(job["url"], wait_until="load")
            result["status"] = response.status if response else None
            if job["op"] in {"submit", "upload"}:
                for selector, value in job.get("fields", {}).items():
                    page.fill(selector, value)
                if job["op"] == "upload":
                    page.set_input_files(job["file_selector"], job["upload_path"])
                with page.expect_navigation(wait_until="load"):
                    page.click(job["submit_selector"])
                result["submitted"] = True
            page.wait_for_load_state("load")
            text = page.inner_text("body")
            limit = int(job.get("max_text_chars", 20000))
            result.update({
                "ok": True,
                "final_url": page.url,
                "title": page.title(),
                "text": text[:limit],
                "text_truncated": len(text) > limit,
            })
            page.screenshot(path=f"{OUT}/screenshot.png")
        except PlaywrightError as exc:
            result["error"] = str(exc).splitlines()[0][:300]
            try:
                page.screenshot(path=f"{OUT}/screenshot.png")
            except PlaywrightError:
                pass
        finally:
            browser.close()
    result["requests"] = {"total": len(log), "blocked": sum(1 for r in log if r["blocked"])}
    with open(f"{OUT}/requests.jsonl", "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(entry) + "\n" for entry in log)
    with open(f"{OUT}/result.json", "w", encoding="utf-8") as handle:
        json.dump({**result, "finished_at": time.time()}, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
