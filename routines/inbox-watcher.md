---
name: inbox_watcher
description: Watch ~/Downloads for newly added files and save a short note summary.
watch: "~/Downloads"
deliver: note, notify
enabled: false
---

Inspect the newly detected file path(s) in the trigger context using `read_file` (or report file type/size via `run_shell` if binary), and summarize what it is in 2 concise sentences.
