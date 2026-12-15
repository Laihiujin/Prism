---
name: hermes-private-computer
description: Inspect and operate the private Linux desktop attached to this Hermes gateway.
---

Run `python /app/deploy/docker/hermes-computer.py status` in your own gateway. If it fails, report that the private desktop is unavailable; do not fall back to another bot or Prism's shared desktop.

If the `trycua_private` MCP is present, use it to list and capture an exact window first. Use accessible targets only when the driver returns a usable tree; otherwise use the fresh window image or the Prism X11 commands below. Do not switch drivers and repeat a click or typing operation until you have checked whether the first operation took effect. The local operator's required approvals still apply.

- `open https://example.com/` opens a page in this desktop's browser profile.
- `screenshot task-01.png` writes a new screenshot to the local desktop volume. Use a fresh filename; no files are overwritten. Use the reported path to inspect the image.
- `move 320 240`, `click 320 240`, and `key Return` operate on the same screen seen by the operator's viewer. Take a new screenshot after an action before relying on coordinates again.
- For the original internal official-media collector, run python /app/deploy/docker/hermes-computer.py collector status. Use collector open PLATFORM to open the original popup. Log in to the authorized creator page in the same window, and select only the platform specified for the current task (opening the popup does not change its selections). Only run a real sync or enable a schedule if the operator explicitly requests that action and its platform scope. Never expose embedded credentials or raw diagnostics.

Never transfer screenshots, passwords, session material, or personal data without the user's approval. If a site requests a CAPTCHA or identity check, stop and leave it to the operator. Do not publish content or submit consequential changes on the operator's behalf without the required approval.
