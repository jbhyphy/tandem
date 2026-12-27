import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "session_brief.py")
const FALLBACK =
  "Tandem briefs are unavailable. Tandem is tiered: call panel for big decisions, plans, stuck work and security; review anything that ships, and call review as part of any review the user asks for; skip simple questions, small edits and lookups."
const CACHE_MS = 60_000

const cache = new Map<string, { text: string; at: number }>()

function briefFor(directory: string): string {
  const cached = cache.get(directory)
  if (cached && Date.now() - cached.at < CACHE_MS) return cached.text
  const run = spawnSync("/usr/bin/python3", [SCRIPT, "--opencode"], {
    cwd: directory,
    encoding: "utf8",
    timeout: 15000,
  })
  if (run.status === 0 && run.stdout.trim()) {
    const text = run.stdout.trim()
    cache.set(directory, { text, at: Date.now() })
    return text
  }
  return FALLBACK
}

export default Plugin.define({
  id: "tandem-brief",
  async setup(ctx) {
    await ctx.session.hook("context", (event) => {
      if (event.kind && event.kind !== "primary") return
      event.system.push({ type: "text", text: briefFor(ctx.location.directory) })
    })
  },
})
