---
name: daily_brief
description: Morning check of Mac system health and active repo git status.
schedule: "0 9 * * *"
deliver: notify
enabled: false
---

Run `system_health` and `git_summary`, then produce a crisp 3-bullet morning status brief highlighting any disk warnings, heavy processes, or uncommitted changes.
